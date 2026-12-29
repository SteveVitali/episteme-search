"""The Compose files, the Dockerfiles and the one db pin (spec Part 03 §3.1, §11.3, §11.4.2; REQ-C1-01, REQ-E1-02).

`docker compose config` resolves each file as Docker will run it; the assertions read that output, not the YAML.
It needs the Docker CLI only, not a running daemon.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from es.api.__main__ import GRACE_S
from tests.support.pins import REPO_ROOT, db_base_digest, db_base_image, from_images

SERVICES = {"db", "migrate", "api", "worker", "extract", "proxy"}
APP_SERVICES = {"migrate", "api", "worker", "extract"}
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
# Stand-in release values: a release supplies the real ones (Part 09 §9.9).
RELEASE_ENV = {
    "ES_REGISTRY": "registry.invalid/project/es",
    "ES_APP_DIGEST": "sha256:" + "a" * 64,
    "ES_DB_DIGEST": "sha256:" + "b" * 64,
    "ES_BACKUP_BUCKET": "project-es-backup",  # es-deploy writes it from the project (M4c.5a)
}
MIB = 2**20


@cache
def compose_config(name: str) -> dict[str, Any]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ES_", "COMPOSE_"))}
    if name == "compose.prod.yaml":
        env.update(RELEASE_ENV)
    proc = subprocess.run(
        ["docker", "compose", "-f", name, "config", "--format", "json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)  # type: ignore[no-any-return]


BOTH = pytest.mark.parametrize("name", ["compose.prod.yaml", "compose.yaml"])


def _mem(service: dict[str, Any]) -> int:
    return int(service["mem_limit"])


@BOTH
def test_exactly_the_six_services(name: str) -> None:
    assert set(compose_config(name)["services"]) == SERVICES


@BOTH
def test_one_app_image_serves_four_services(name: str) -> None:
    services = compose_config(name)["services"]
    images = {services[s]["image"] for s in APP_SERVICES}
    assert len(images) == 1
    assert services["db"]["image"] not in images


@BOTH
def test_service_commands(name: str) -> None:
    services = compose_config(name)["services"]
    assert services["db"]["command"] == ["postgres", "-c", "config_file=/etc/postgresql/postgresql.conf"]
    assert services["migrate"]["command"] == ["python", "-m", "es.ops.migrate_and_gate"]
    assert services["worker"]["command"] == ["python", "-m", "es.worker"]
    assert services["extract"]["command"] == ["python", "-m", "es.extract"]
    # From M1.2a the api starts through es.api's entry, which reads --forwarded-allow-ips from config/edge.toml (one
    # source for the proxy trust setting); its uvicorn options are tested in tests/unit/test_client_ip.py.
    assert services["api"]["command"] == ["python", "-m", "es.api"]
    assert services["api"]["stop_grace_period"] == f"{GRACE_S + 2}s"  # §9.5: uvicorn's grace, and time to settle


@BOTH
def test_start_order(name: str) -> None:
    services = compose_config(name)["services"]
    assert services["migrate"]["depends_on"]["db"]["condition"] == "service_healthy"
    for service in ("api", "worker"):
        assert services[service]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert "depends_on" not in services["extract"]
    assert "depends_on" not in services["proxy"]
    assert services["db"]["healthcheck"]["test"][:2] == ["CMD", "pg_isready"]


@BOTH
def test_extract_is_isolated(name: str) -> None:
    services = compose_config(name)["services"]
    extract = services["extract"]
    assert extract["network_mode"] == "none"
    assert "networks" not in extract
    assert extract["read_only"] is True
    assert extract["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in extract["security_opt"]
    assert "secrets" not in extract
    assert not extract.get("environment")
    uids = {services[s].get("user") for s in APP_SERVICES - {"extract"}}
    assert extract["user"] and extract["user"] not in uids  # its own uid
    targets = [v["target"] for v in extract["volumes"]]
    assert targets == ["/run/extract"]
    assert not any(t == "/run/es" or t.startswith("/run/es/") for t in targets)
    socket_volumes = {v["source"] for v in extract["volumes"]}
    worker_volumes = {v["source"]: v["target"] for v in services["worker"]["volumes"]}
    assert socket_volumes <= set(worker_volumes)  # its only link is the socket shared with worker
    volume = compose_config(name)["volumes"][next(iter(socket_volumes))]
    assert volume["driver_opts"]["type"] == "tmpfs"


@BOTH
def test_memory_limits_and_restarts(name: str) -> None:
    services = compose_config(name)["services"]
    assert _mem(services["api"]) == 1024 * MIB
    assert _mem(services["worker"]) == 1536 * MIB
    assert _mem(services["extract"]) == 1024 * MIB
    assert _mem(services["proxy"]) == 192 * MIB
    assert "mem_limit" not in services["db"]
    assert int(services["db"]["shm_size"]) == 1024 * MIB
    for service in SERVICES - {"migrate"}:
        assert services[service]["restart"] == "unless-stopped", service
    assert services["migrate"]["restart"] == "no"


@BOTH
def test_networks(name: str) -> None:
    config = compose_config(name)
    services = config["services"]
    members: dict[str, set[str]] = {}
    for service, spec in services.items():
        for network in spec.get("networks", {}):
            members.setdefault(network, set()).add(service)
    assert members == {"edge": {"proxy", "api"}, "data": {"db", "migrate", "api", "worker"}}
    assert not set(services["proxy"]["networks"]) & set(services["db"]["networks"])
    (pool,) = config["networks"]["edge"]["ipam"]["config"]
    proxy_address = ipaddress.IPv4Address(services["proxy"]["networks"]["edge"]["ipv4_address"])
    assert proxy_address in ipaddress.IPv4Network(pool["subnet"])
    # M4c.4b: the dynamic addresses come from ip_range, which leaves the proxy's out, so an api that joins the network
    # first (es-deploy's step 5 before step 6) cannot take it.
    assert ipaddress.IPv4Network(pool["ip_range"]).subnet_of(ipaddress.IPv4Network(pool["subnet"]))
    assert proxy_address not in ipaddress.IPv4Network(pool["ip_range"])


def test_prod_only_proxy_publishes_a_port() -> None:
    services = compose_config("compose.prod.yaml")["services"]
    published = {s for s, spec in services.items() if spec.get("ports")}
    assert published == {"proxy"}
    assert [(p["target"], str(p["published"])) for p in services["proxy"]["ports"]] == [(443, "443")]


def test_local_ports_bind_loopback_only() -> None:
    services = compose_config("compose.yaml")["services"]
    for service, spec in services.items():
        for port in spec.get("ports", []):
            assert port["host_ip"] == "127.0.0.1", service


def test_prod_images_are_pinned_by_digest() -> None:
    services = compose_config("compose.prod.yaml")["services"]
    for service in SERVICES:
        assert DIGEST.search(services[service]["image"]), service
        assert "build" not in services[service]
    assert services["migrate"]["image"].endswith("/app@" + RELEASE_ENV["ES_APP_DIGEST"])
    assert services["db"]["image"].endswith("/db@" + RELEASE_ENV["ES_DB_DIGEST"])
    assert services["proxy"]["image"].startswith("caddy:")


def test_prod_requires_the_release_values() -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ES_", "COMPOSE_"))}
    proc = subprocess.run(
        ["docker", "compose", "-f", "compose.prod.yaml", "config"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "ES_REGISTRY" in proc.stderr or "ES_APP_DIGEST" in proc.stderr


def test_prod_logs_through_journald_and_uses_file_secrets() -> None:
    config = compose_config("compose.prod.yaml")
    for service, spec in config["services"].items():
        assert spec["logging"]["driver"] == "journald", service
    assert config["secrets"]
    for secret in config["secrets"].values():
        assert secret["file"].startswith("/run/es/secrets/")
    db = config["services"]["db"]
    assert db["environment"]["POSTGRES_PASSWORD_FILE"].startswith("/run/secrets/")
    for spec in config["services"].values():
        for value in (spec.get("environment") or {}).values():
            assert "PASSWORD=" not in str(value)


def test_the_safety_store_is_the_bucket_in_prod_and_a_directory_locally() -> None:
    """Part 03 §3.11.1's store port (M4c.5a): the services that write a safety record read ``ES_BACKUP_BUCKET`` in
    production and never ``ES_SAFETY_DIR``, which ``es.shell.safety.store_from_env`` would prefer."""
    prod, local = compose_config("compose.prod.yaml")["services"], compose_config("compose.yaml")["services"]
    for name in ("migrate", "api", "worker"):
        assert prod[name]["environment"]["ES_BACKUP_BUCKET"] == "project-es-backup", name
        assert "ES_SAFETY_DIR" not in prod[name]["environment"], name
        assert local[name]["environment"]["ES_SAFETY_DIR"] == "/run/es-safety", name
        assert "ES_BACKUP_BUCKET" not in local[name]["environment"], name
    assert all("ES_SAFETY_DIR" not in (spec.get("environment") or {}) for spec in prod.values())


def test_local_stack_has_no_cloud_credential_and_only_generated_app_keys() -> None:
    """§3.1: compose.yaml carries no cloud credential (15_E1 D4). From M1.2a its only file secrets are the local
    stand-ins of §9.8's app keys that `make local-secrets` generates under the git-ignored .secrets/local/ (ADR-013);
    no secret travels in the environment (I-8)."""
    config = compose_config("compose.yaml")
    banned = re.compile(r"GOOGLE_|GCLOUD|CLOUDSDK|AWS_|AZURE_|_KEY$|_TOKEN$|PASSWORD|SECRET")
    for service, spec in config["services"].items():
        for key in spec.get("environment") or {}:
            assert not banned.search(key), (service, key)
    local = REPO_ROOT / ".secrets" / "local"
    for name, secret in config.get("secrets", {}).items():
        assert name.startswith("es-app-keys.") or name == "es-legal", name  # es-legal: invented values (M4b.4)
        assert Path(secret["file"]).parent == local, name
    ignored = subprocess.run(["git", "check-ignore", "-q", ".secrets/local/x"], cwd=REPO_ROOT, check=False)
    assert ignored.returncode == 0  # never committed
    assert ".secrets" not in (REPO_ROOT / ".dockerignore").read_text()  # the build context is an allow-list
    makefile = (REPO_ROOT / "Makefile").read_text()
    names = re.search(r"^LOCAL_SECRET_NAMES := (.*)$", makefile, re.MULTILINE)
    assert names is not None and set(names[1].split()) | {"es-legal"} == set(config.get("secrets", {}))


def test_local_db_superuser_is_the_owner_and_each_service_connects_as_its_role() -> None:
    """migrate connects as es_owner, the superuser owner; from migration 0002 api connects as es_api and worker as
    es_worker (Part 03 §3.2.3), each without a password (I-8): the local db trusts connections on its private network
    and loopback port. extract has no database."""
    services = compose_config("compose.yaml")["services"]
    assert services["db"]["environment"]["POSTGRES_USER"] == "es_owner"
    assert services["db"]["environment"]["POSTGRES_DB"] == "es"
    assert services["db"]["healthcheck"]["test"][-4:] == ["-U", "es_owner", "-d", "es"]
    roles = {"migrate": "es_owner", "api": "es_api", "worker": "es_worker"}
    for service, role in roles.items():
        assert services[service]["environment"]["ES_DATABASE_URL"] == f"postgresql://{role}@db:5432/es", service
    assert "ES_DATABASE_URL" not in (services["extract"].get("environment") or {})
    assert [s["source"] for s in services["api"]["secrets"]] == [
        "es-app-keys.ip_key", "es-app-keys.webhook_master", "es-app-keys.cursor_key",
        "es-app-keys.cookie_key", "es-app-keys.identity_key",  # M4b.1: the console's keys (Part 08 §8.1, §8.2)
        "es-legal",  # M4b.4: §8.10's placeholders
    ]  # fmt: skip
    assert [s["source"] for s in services["worker"]["secrets"]] == [
        "es-app-keys.webhook_master",
        "es-app-keys.cursor_key",
    ]  # fmt: skip  (M4a.4: the slots sign and build resume_after; ADR-064)


def test_local_builds_from_this_tree_and_proxy_matches_prod() -> None:
    local = compose_config("compose.yaml")["services"]
    prod = compose_config("compose.prod.yaml")["services"]
    assert Path(local["db"]["build"]["dockerfile"]).as_posix().endswith("docker/db/Dockerfile")
    for service in APP_SERVICES:
        assert Path(local[service]["build"]["dockerfile"]).name == "Dockerfile"
    assert local["proxy"]["image"] == prod["proxy"]["image"]
    assert DIGEST.search(local["proxy"]["image"])


# ---- the proxy (Part 09 §9.3, §9.5; REQ-F1-02, REQ-F1-03, REQ-F1-04; M4c.4a) ---------------------------------------

STAGING_CA = "https://acme-staging-v02.api.letsencrypt.org/directory"


@BOTH
def test_the_proxy_runs_section_9_5s_container(name: str) -> None:
    """The official image's own command over ``ops/Caddyfile``, read-only, every capability dropped but the bind of
    443, ``/config`` a tmpfs, 160 MiB for Go's heap inside the 192 MiB limit."""
    proxy = compose_config(name)["services"]["proxy"]
    assert proxy.get("command") is None and proxy.get("entrypoint") is None
    assert proxy["read_only"] is True
    assert proxy["cap_drop"] == ["ALL"] and proxy["cap_add"] == ["NET_BIND_SERVICE"]
    assert "no-new-privileges:true" in proxy["security_opt"]
    assert proxy["tmpfs"] == ["/config"]
    assert proxy["environment"]["GOMEMLIMIT"] == "160MiB"
    mounts = {v["target"]: v for v in proxy["volumes"]}
    if name == "compose.prod.yaml":  # the directory es-deploy installs the release's Caddyfile into (§9.9 step 6)
        assert set(mounts) == {"/data", "/etc/caddy"}
        assert mounts["/etc/caddy"]["read_only"] is True and mounts["/etc/caddy"]["source"] == "/var/lib/es/proxy"
    else:
        assert set(mounts) == {"/data", "/etc/caddy/Caddyfile"}
        caddyfile = mounts["/etc/caddy/Caddyfile"]
        assert caddyfile["read_only"] is True and Path(caddyfile["source"]) == REPO_ROOT / "ops" / "Caddyfile"
    assert "depends_on" not in proxy  # it holds requests while api is down (§9.5), so it never waits for it


def test_prod_proxy_keeps_its_certificates_on_the_boot_disk_and_starts_on_staging() -> None:
    """REQ-F1-03: the ACME store is ``/var/lib/es/caddy`` on the boot disk, never under ``/srv`` (es-data, the one
    snapshot target). REQ-F1-04: a new host starts on Let's Encrypt staging; the host's env file switches it."""
    proxy = compose_config("compose.prod.yaml")["services"]["proxy"]
    data = next(v for v in proxy["volumes"] if v["target"] == "/data")
    assert (data["type"], data["source"]) == ("bind", "/var/lib/es/caddy")
    assert proxy["environment"]["ES_TLS_ISSUER"] == "acme"
    assert proxy["environment"]["ES_ACME_DIR"] == STAGING_CA
    production = "https://acme-v02.api.letsencrypt.org/directory"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ES_", "COMPOSE_"))}
    env.update(RELEASE_ENV, ES_ACME_DIR=production)
    proc = subprocess.run(["docker", "compose", "-f", "compose.prod.yaml", "config", "--format", "json"],
                          cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=True)  # fmt: skip
    assert json.loads(proc.stdout)["services"]["proxy"]["environment"]["ES_ACME_DIR"] == production


def test_local_proxy_uses_tls_internal_and_reaches_no_ca() -> None:
    proxy = compose_config("compose.yaml")["services"]["proxy"]
    assert proxy["environment"]["ES_TLS_ISSUER"] == "internal"
    assert "ES_ACME_DIR" not in proxy["environment"]


# ---- Dockerfiles and the one db pin ------------------------------------------------------------------------------


def _spec_db_base() -> tuple[str, str]:
    """The base image and digest Part 03 §3.1 names, read from the spec."""
    text = (REPO_ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")
    section = text.split("## 3.1 Processes, images and network shape", 1)[1].split("### 3.1.1", 1)[0]
    image = re.search(r"built from `([^`]+)` by digest", section)
    digest = re.search(r"\*\*Base image digest:\*\* `(sha256:[0-9a-f]{64})`", section)
    assert image and digest
    return image.group(1), digest.group(1)


def test_db_builds_from_exactly_the_spec_base_digest() -> None:
    image, digest = _spec_db_base()
    assert db_base_image() == f"{image}@{digest}"
    assert db_base_digest() == digest


def test_the_db_digest_lives_in_one_file() -> None:
    """Wherever the digest is needed it is read from docker/db/Dockerfile (§11.4.2): no other file holds it."""
    hex_digest = db_base_digest().removeprefix("sha256:")
    # build/ is git-ignored local output (an early-VM run's log prints the image it pulled), never a source of the pin
    skip = {".git", ".venv", "docs", "build", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"}
    holders = []
    for path in REPO_ROOT.rglob("*"):
        rel = path.relative_to(REPO_ROOT)
        if not path.is_file() or skip & set(rel.parts) or path.suffix in {".lock", ".pyc"}:
            continue
        try:
            if hex_digest in path.read_text(encoding="utf-8"):
                holders.append(rel.as_posix())
        except UnicodeDecodeError:
            continue
    assert holders == ["docker/db/Dockerfile"]


@pytest.mark.parametrize("dockerfile", ["Dockerfile", "docker/db/Dockerfile"])
def test_every_base_image_is_pinned_by_digest(dockerfile: str) -> None:
    images = from_images(REPO_ROOT / dockerfile)
    assert images
    for image in images:
        assert DIGEST.search(image), image


def _stages(text: str) -> list[list[str]]:
    """Each stage's lines, from its FROM line on."""
    stages: list[list[str]] = []
    for line in text.splitlines():
        if line.startswith("FROM"):
            stages.append([])
        if stages:
            stages[-1].append(line)
    return stages


def test_app_image_copies_only_the_product() -> None:
    text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    *builders, final = _stages(text)
    sources = [line.split()[1] for line in final if line.startswith("COPY") and "--from=" not in line]
    # config/: the files es/config reads (M0.2; §9.9); data/: the registry versions the loader reads (M0.4; §11.3)
    # legal/: the texts /legal renders (Part 08 §8.10; M4b.4); /app/release/: the release's files outside containers,
    # which es-deploy copies to the VM and no process in the image reads (Part 09 §9.9 "Release contents"; M4c.4b)
    assert sources == ["es/", "config/", "data/", "legal/", "compose.prod.yaml", "ops/Caddyfile", "ops/vm/"]
    release = [line.split() for line in final if line.startswith("COPY") and "/app/release/" in line]
    assert [words[2] for words in release] == [
        "/app/release/compose.prod.yaml", "/app/release/ops/Caddyfile", "/app/release/ops/vm/"
    ]  # fmt: skip
    # The final stage takes the dependency set and the built docs (M4b.3, §8.9), never docs/ or CHANGELOG.md themselves.
    assert [line.split()[1:3] for line in final if "--from=" in line] == [
        ["--from=deps", "/opt/venv"], ["--from=site", "/site/"]
    ]  # fmt: skip
    site = next(s for s in builders if s[0].endswith(" AS site"))
    assert [line.split()[1] for line in site if line.startswith("COPY") and "--from=" not in line] == [
        "es/", "config/", "data/", "docs/site/", "CHANGELOG.md"
    ]  # fmt: skip
    assert "--no-dev" in text and "--locked" in text and "--no-build" in text
    assert "--extra" not in text and "--all-extras" not in text  # no evaluation or operations SDKs
    rules = [
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert rules[0] == "*"  # deny-all first, then an allow-list
    allowed = {line[1:].rstrip("/") for line in rules if line.startswith("!")}
    assert {"es", "config", "data", "legal"} <= allowed
    assert not {a for a in allowed if a in {"eval", "tests", "ops"} or a.startswith(("eval/", "tests/", "ops/infra"))}


def test_postgresql_conf_is_baked_into_the_db_image() -> None:
    text = (REPO_ROOT / "docker" / "db" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY ops/postgresql.conf /etc/postgresql/postgresql.conf" in text
    assert 'CMD ["postgres", "-c", "config_file=/etc/postgresql/postgresql.conf"]' in text


def test_es_admin_in_api_reads_the_same_contact_url_as_the_worker() -> None:
    """M4c.10b (ADR-088; OPEN FINDINGS 2026-12-29): ``es-admin`` runs in ``api`` (Part 08 §8.12) and ``backfill seed``
    builds the real CC-NEWS client, whose user agent names ``ES_CCNEWS_CONTACT_URL`` (Part 04 §4.3). ``api`` carries
    the same entry as ``worker``, from the same host env file; unset, both are empty."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ES_", "COMPOSE_"))}
    url = "https://contact.example/es"  # a stand-in: the real value is configuration outside the repository
    env.update(RELEASE_ENV, ES_CCNEWS_CONTACT_URL=url)
    proc = subprocess.run(["docker", "compose", "-f", "compose.prod.yaml", "config", "--format", "json"],
                          cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=True)  # fmt: skip
    services = json.loads(proc.stdout)["services"]
    assert services["api"]["environment"]["ES_CCNEWS_CONTACT_URL"] == url
    assert services["worker"]["environment"]["ES_CCNEWS_CONTACT_URL"] == url
    unset = compose_config("compose.prod.yaml")["services"]
    assert unset["api"]["environment"]["ES_CCNEWS_CONTACT_URL"] == unset["worker"]["environment"][
        "ES_CCNEWS_CONTACT_URL"] == ""  # fmt: skip
