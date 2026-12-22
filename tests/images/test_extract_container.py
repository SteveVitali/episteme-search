"""The ``extract`` container (spec Part 04 §4.6 "Sandbox", Part 03 §3.1; REQ-C3-09; M0.6 AC 1).

A Compose test on the built app image, in its own Compose project (the local stack is untouched):

1. with the audit hook *not* installed, a probe in the ``extract`` service as ``compose.yaml`` runs it finds every
   secret path unreadable and every outbound connection and name lookup failing, and an environment without a secret;
2. the service started by Compose serves a record to a client in the ``worker`` service over the shared socket volume,
   its only link, with the child's address space capped (Linux).

Run by the ``images`` workflow (with the other image tests), by ``nightly`` and locally:
``ES_APP_IMAGE=es-app:local uv run pytest -m image tests/images/test_extract_container.py``.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Iterator

import pytest

from tests.support.pins import REPO_ROOT

pytestmark = pytest.mark.image

PROJECT = "es-extract-test"
COMPOSE_IMAGE = "es-app:local"  # the image compose.yaml names for the app services
# Every place a secret lives in either Compose file (compose.prod.yaml: /run/es/secrets on the host, Compose secrets
# at /run/secrets), plus a root-only file.
SECRET_PATHS = (
    "/run/es",
    "/run/es/secrets",
    "/run/es/secrets/db/es-db",
    "/run/secrets",
    "/run/secrets/es-db",
    "/etc/shadow",
)
NO_HOOK_PROBE = f"""
import json, os, socket
def attempt(action):
    try:
        action()
    except Exception as e:
        return type(e).__name__
    return "allowed"
def connect(host, port):
    with socket.create_connection((host, port), timeout=3):
        pass
def read(path):
    with open(path, "rb") as f:
        f.read(1)
report = {{
    "uid": os.getuid(),
    "environ": sorted(os.environ),
    "secrets": {{p: attempt(lambda p=p: read(p)) for p in {SECRET_PATHS!r}}},
    "listdir_run_es": attempt(lambda: os.listdir("/run/es")),
    "connect_ip": attempt(lambda: connect("192.0.2.1", 443)),
    "connect_public": attempt(lambda: connect("1.1.1.1", 53)),
    "resolve": attempt(lambda: socket.getaddrinfo("example.com", 443)),
    "write_root": attempt(lambda: open("/app/written", "w").close()),
    "interfaces": sorted(n for _, n in socket.if_nameindex()),
    "ipv4_routes": open("/proc/net/route").read().splitlines()[1:],
}}
print(json.dumps(report))
"""
CLIENT = """
import json
from es.extract.client import ExtractClient
from es.sources.ccnews.records import RecordInput, Extracted
html = (b'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Ferry dock opens</title>'
        b'<meta name="description" content="The harbor authority opened its new ferry dock on Saturday.">'
        b'</head><body><article><p>The harbor authority opened its new ferry dock on Saturday. '
        + b'Residents watched the first crossing from the pier while volunteers handed out maps. ' * 12
        + b'</p></article></body></html>')
record = RecordInput("crawl-data/CC-NEWS/2026/01/x.warc.gz", 0, len(html), "<urn:uuid:1>",
                     "https://gazette.example/news/ferry", "2026-01-31T23:50:00Z", (), html, 0)
batch = ExtractClient().extract([record])
result = batch.results[0]
print(json.dumps({"vid": batch.extraction_vid, "type": type(result).__name__,
                  "title": result.observation.title if isinstance(result, Extracted) else None,
                  "words": len((result.observation.body_text or "").split()) if isinstance(result, Extracted) else 0}))
"""
SECRET_NAME = ("SECRET", "TOKEN", "PASSWORD", "KEY", "DATABASE", "DSN", "ES_")


def compose(*args: str, check: bool = True, timeout: float = 300) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ES_", "COMPOSE_"))}
    done = subprocess.run(
        ["docker", "compose", "-p", PROJECT, "-f", "compose.yaml", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    if check and done.returncode != 0:
        pytest.fail(f"docker compose {args[0]} exited {done.returncode}:\n{done.stdout}\n{done.stderr}")
    return done


@pytest.fixture(scope="module")
def project(app_image: str) -> Iterator[None]:
    if app_image != COMPOSE_IMAGE:  # the images workflow builds es-app:ci; compose.yaml runs es-app:local
        subprocess.run(["docker", "tag", app_image, COMPOSE_IMAGE], check=True, timeout=60)
    compose("down", "--volumes", "--remove-orphans", check=False)
    # From M4a.4 the worker mounts the webhook master and cursor_key (compose.yaml); compose refuses a missing bind
    # source, so the git-ignored local stand-ins are made as `make up` makes them (ADR-013, ADR-064).
    subprocess.run(["make", "local-secrets"], cwd=REPO_ROOT, check=True, timeout=60)
    try:
        yield
    finally:
        compose("down", "--volumes", "--remove-orphans", check=False)


def test_without_the_hook_secrets_and_the_network_are_out_of_reach(project: None) -> None:
    out = compose("run", "--rm", "--no-deps", "-T", "extract", "python", "-c", NO_HOOK_PROBE)
    report = json.loads(out.stdout.strip().splitlines()[-1])
    assert report["uid"] == 10002  # its own uid
    assert all(outcome != "allowed" for outcome in report["secrets"].values()), report["secrets"]
    assert report["listdir_run_es"] == "FileNotFoundError"  # no /run/es mount
    assert report["connect_ip"] != "allowed" and report["connect_public"] != "allowed"
    assert report["resolve"] == "gaierror"
    assert report["write_root"] == "OSError"  # read-only root
    # network_mode: none: loopback and the kernel's idle fallback tunnel devices, no ethernet link and no route
    assert "lo" in report["interfaces"] and not [i for i in report["interfaces"] if i.startswith(("eth", "veth"))]
    assert report["ipv4_routes"] == []
    leaked = [k for k in report["environ"] if any(word in k.upper() for word in SECRET_NAME)]
    assert not leaked, leaked


def test_the_service_serves_the_worker_over_the_socket_with_its_limits(project: None) -> None:
    compose("up", "--detach", "--no-deps", "--no-build", "extract")
    deadline = time.monotonic() + 90
    logs = ""
    while time.monotonic() < deadline and "serving" not in logs:
        time.sleep(1)
        logs = compose("logs", "extract").stdout
    assert "serving trafilatura-2.0.0/default-v1 on /run/extract/extract.sock" in logs, logs
    assert "memory limit on" in logs  # RLIMIT_AS at 1 GiB holds in the Linux container
    out = compose("run", "--rm", "--no-deps", "-T", "worker", "python", "-c", CLIENT)
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result == {"vid": "trafilatura-2.0.0/default-v1", "type": "Extracted", "title": "Ferry dock opens"} | {
        "words": result["words"]
    }
    assert result["words"] >= 100
