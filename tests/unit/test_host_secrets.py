"""The host side of the secrets (Part 09 §9.8 "Delivery", §9.1 "Storage from containers"; REQ-D1-15; I-8): the shared
path table read on both sides, ``es-secrets``' files, the storage token, the role passwords (D-M1.2a-1) and the
Google calls behind them, on fakes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import stat
from pathlib import Path

import pytest
from es_host import db_roles, gcp_token
from es_host.google import IAMCREDENTIALS, SECRETMANAGER, GoogleError, Session
from es_host.secrets import CONSUMER_UID, HOST_FILES, SecretError, plan, write

from es.config.secrets import SECRET_FILES
from tests.support.pins import REPO_ROOT
from tests.unit.test_compose import compose_config

APP_KEYS = {
    "cookie_key": "c" * 64,
    "ip_key": "i" * 64,
    "identity_key": "d" * 64,
    "webhook_master": "w" * 64,
    "cursor_key": "u" * 64,
    "probe_key": "p" * 64,
}  # fmt: skip  (no probe_api_key: not minted yet)
APP_ACCOUNT = "{}@p-1.iam.gserviceaccount.com".format("es-app")  # the address form tests/unit/test_infra_iam.py uses
DB = {"es_owner": "owner-pw", "es_api": "api-pw", "es_worker": "worker-pw"}
STORED = {
    "es-anthropic": b"anthropic-key",
    "es-voyage": b"voyage-key",
    "es-app-keys": json.dumps(APP_KEYS).encode(),
    "es-db": json.dumps(DB).encode(),
    "es-legal": b'{"ENTITY_NAME":"x"}',
}  # fmt: skip  (es-github-oauth: none)


def test_the_host_table_is_the_readers_table_plus_the_hosts_own_files() -> None:
    """The shared path table on both sides: every (consumer, file) the in-process reader expects is one the host
    writes, and the host writes no other container file; `host` rows are the probe's (§9.8 `probe_key`,
    `probe_api_key`)."""
    reader = {(c, f.name) for f in SECRET_FILES.values() for c in f.consumers}
    host = {(item.consumer, item.name) for item in plan()}
    assert {pair for pair in host if pair[0] != "host"} == reader
    assert {name for consumer, name in host if consumer == "host"} == {
        "es-app-keys.probe_key", "es-app-keys.probe_api_key"
    }  # fmt: skip
    assert {f.secret for f in SECRET_FILES.values()} == {item.secret for item in plan()}
    assert set(HOST_FILES) - set(SECRET_FILES) == {"es-app-keys.probe_api_key"}


def test_each_production_service_mounts_exactly_the_files_the_host_writes_for_it() -> None:
    """REQ-D1-15: `compose.prod.yaml` gives each container §9.8's files and no other: `extract` none, the worker no
    Anthropic key; each source is the host's file for that consumer, each target the reader's file name."""
    config = compose_config("compose.prod.yaml")
    expected: dict[str, set[str]] = {}
    for item in plan():
        if item.consumer != "host":
            expected.setdefault(item.consumer, set()).add(item.name)
    for service, spec in config["services"].items():
        mounted = {s["target"]: s["source"] for s in spec.get("secrets", [])}
        assert set(mounted) == expected.get(service, set()), service
        for target, source in mounted.items():
            assert source == f"{service}.{target}"
            assert config["secrets"][source]["file"] == f"/run/es/secrets/{service}/{target}"
    assert "secrets" not in config["services"]["extract"]
    assert "es-anthropic" not in {s["target"] for s in config["services"]["worker"]["secrets"]}


def test_es_secrets_writes_members_and_roles_apart_and_an_empty_file_for_what_is_not_set(tmp_path: Path) -> None:
    report = write(STORED.get, tmp_path)
    secrets = tmp_path / "secrets"
    assert (secrets / "api" / "es-app-keys.ip_key").read_bytes() == APP_KEYS["ip_key"].encode()
    assert (secrets / "worker" / "es-app-keys.cursor_key").read_bytes() == APP_KEYS["cursor_key"].encode()
    # each consumer's es-db is its own role's password: the db and migrate es_owner's, api es_api's, worker es_worker's
    assert {c: (secrets / c / "es-db").read_text() for c in ("db", "migrate", "api", "worker")} == {
        "db": "owner-pw", "migrate": "owner-pw", "api": "api-pw", "worker": "worker-pw",
    }  # fmt: skip
    assert (secrets / "api" / "es-anthropic").read_bytes() == b"anthropic-key"
    assert not (secrets / "worker" / "es-anthropic").exists()
    # no version (es-github-oauth) and an unset member (probe_api_key): empty files, which the reader treats as absent
    assert (secrets / "api" / "es-github-oauth").read_bytes() == b""
    assert (secrets / "host" / "es-app-keys.probe_api_key").read_bytes() == b""
    for item in plan():
        path = item.path(tmp_path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o400, path
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert len(report) == len(list(plan()))
    text = "\n".join(report)
    for value in [*APP_KEYS.values(), *DB.values(), "anthropic-key"]:
        assert value not in text  # output names files, never a value


def test_a_rerun_replaces_every_file_and_the_owners_are_the_reading_containers(tmp_path: Path) -> None:
    write(STORED.get, tmp_path)
    write({**STORED, "es-voyage": b"rotated"}.get, tmp_path)  # RB-6: a new version, then `systemctl reload`
    assert (tmp_path / "secrets" / "worker" / "es-voyage").read_bytes() == b"rotated"
    assert not list((tmp_path / "secrets").rglob(".*.new"))
    assert CONSUMER_UID == {"db": 999, "migrate": 10001, "api": 10001, "worker": 10001, "host": 0}
    dockerfile = (Path(__file__).parents[2] / "Dockerfile").read_text()
    assert "--uid 10001" in dockerfile  # the app image's user, who reads the app services' files


@pytest.mark.parametrize("payload", [b"not json", b"[1, 2]", json.dumps({"ip_key": 7}).encode()])
def test_a_malformed_bundle_fails_naming_the_secret_never_its_content(tmp_path: Path, payload: bytes) -> None:
    write(STORED.get, tmp_path)
    before = {p: p.read_bytes() for p in (tmp_path / "secrets").rglob("*") if p.is_file()}
    with pytest.raises(SecretError) as caught:
        write({**STORED, "es-voyage": b"rotated", "es-app-keys": payload}.get, tmp_path)
    assert "es-app-keys" in str(caught.value) and "7" not in str(caught.value)
    # Nothing is written before every payload is checked: the last good run's files stay, es-voyage included.
    assert {p: p.read_bytes() for p in (tmp_path / "secrets").rglob("*") if p.is_file()} == before


def test_the_storage_token_is_written_for_the_app_uid_in_a_directory_the_containers_mount(tmp_path: Path) -> None:
    path = gcp_token.write_token("ya29.token", tmp_path)
    assert path == tmp_path / "gcp" / "token" and path.read_text() == "ya29.token"
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o755  # a directory mount: a renewed file is seen at once
    with pytest.raises(ValueError, match="empty"):
        gcp_token.write_token("", tmp_path)
    assert gcp_token.app_account("p-1") == APP_ACCOUNT
    services = compose_config("compose.prod.yaml")["services"]
    for service in ("migrate", "api", "worker"):
        gcp = [v for v in services[service]["volumes"] if v["target"] == "/run/es/gcp"]
        assert gcp and gcp[0]["read_only"] is True and gcp[0]["source"] == "/run/es/gcp", service


def test_the_scram_verifier_matches_rfc_7677s_exchange() -> None:
    """RFC 7677 §3's example (user "user", password "pencil"): the verifier's StoredKey checks the client's proof and
    its ServerKey gives the server's signature, so PostgreSQL accepts the password the file holds (D-M1.2a-1)."""
    salt = base64.b64decode("W22ZaJ0SNY7soEsUEjb6gQ==")
    verifier = db_roles.scram_verifier("pencil", salt, 4096)
    head, keys = verifier.removeprefix("SCRAM-SHA-256$").split("$")
    assert head == "4096:W22ZaJ0SNY7soEsUEjb6gQ=="
    stored, server = (base64.b64decode(k) for k in keys.split(":"))
    nonce = "rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF$k0"
    auth = f"n=user,r=rOprNGfwEbeRWgbNEkqO,r={nonce},s=W22ZaJ0SNY7soEsUEjb6gQ==,i=4096,c=biws,r={nonce}".encode()
    proof = base64.b64decode("dHzbZapWIk4jUhN+Ute9ytag9zjfMHgsqmmiz7AndVQ=")
    signature = hmac.new(stored, auth, hashlib.sha256).digest()
    client_key = bytes(a ^ b for a, b in zip(proof, signature, strict=True))
    assert hashlib.sha256(client_key).digest() == stored
    expected = base64.b64decode("6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4=")
    assert hmac.new(server, auth, hashlib.sha256).digest() == expected


def test_the_role_script_sets_each_role_from_its_own_file_and_holds_no_password(tmp_path: Path) -> None:
    write(STORED.get, tmp_path)
    script = db_roles.alter_statements(run_dir=tmp_path, salt=lambda: b"\x01" * 16)
    setting, *lines = script.splitlines()
    assert setting == "SET log_min_error_statement = panic;"  # a failed ALTER is not logged with its verifier
    assert [line.split()[2] for line in lines] == ["es_owner", "es_api", "es_worker"]
    assert lines[1] == f"ALTER ROLE es_api PASSWORD '{db_roles.scram_verifier('api-pw', b'\x01' * 16)}';"
    for password in DB.values():
        assert password not in script
    # es-stack: es_owner before migrate (a new es-db version), the roles migrate creates after it
    assert db_roles.alter_statements(("es_owner",), tmp_path).splitlines()[1].split()[2] == "es_owner"
    (tmp_path / "secrets" / "api" / "es-db").chmod(0o600)
    (tmp_path / "secrets" / "api" / "es-db").write_bytes(b"api-pw\n")  # as M1.2a's reader sends it: no line break
    assert db_roles.alter_statements(("es_api",), tmp_path, lambda: b"\x01" * 16).splitlines()[1] == lines[1]
    stack = (REPO_ROOT / "ops" / "vm" / "bin" / "es-stack").read_text()
    order = [stack.index(step) for step in ("up --detach --wait db", "roles es_owner\n", "run --rm migrate",
                                            "roles es_api es_worker\n", "up --detach --remove-orphans")]  # fmt: skip
    assert order == sorted(order)
    (tmp_path / "secrets" / "worker" / "es-db").chmod(0o600)
    (tmp_path / "secrets" / "worker" / "es-db").write_bytes(b"")
    with pytest.raises(ValueError, match="es_worker"):
        db_roles.alter_statements(run_dir=tmp_path)


class _Google:
    def __init__(self, replies: dict[str, tuple[int, bytes]]) -> None:
        self.replies, self.calls = replies, []  # type: ignore[var-annotated]

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        self.calls.append((method, url, headers, body))
        return next(reply for prefix, reply in self.replies.items() if url.startswith(prefix))


def test_the_session_reads_latest_versions_and_mints_the_app_token_as_es_vm() -> None:
    data = base64.b64encode(b"value").decode()
    fake = _Google({
        "http://metadata.google.internal/computeMetadata/v1/project": (200, b"p-1"),
        "http://metadata.google.internal/computeMetadata/v1/instance": (200, b'{"access_token": "vm-token"}'),
        f"{SECRETMANAGER}/projects/p-1/secrets/es-voyage/": (200, json.dumps({"payload": {"data": data}}).encode()),
        f"{SECRETMANAGER}/projects/p-1/secrets/es-github-oauth/": (404, b""),
        f"{SECRETMANAGER}/projects/p-1/secrets/es-db/": (403, b"denied"),
        IAMCREDENTIALS: (200, b'{"accessToken": "app-token", "expireTime": "x"}'),
    })  # fmt: skip
    session = Session.from_metadata(fake)
    assert session.latest_secret("es-voyage") == b"value"
    assert session.latest_secret("es-github-oauth") is None
    with pytest.raises(GoogleError, match="es-db: HTTP 403") as caught:
        session.latest_secret("es-db")
    assert "denied" not in str(caught.value)
    assert session.access_token(APP_ACCOUNT, gcp_token.SCOPES, 3600) == "app-token"
    method, url, headers, body = fake.calls[-1]
    assert method == "POST" and url.endswith(f"/serviceAccounts/{APP_ACCOUNT}:generateAccessToken")
    assert headers["Authorization"] == "Bearer vm-token"
    assert json.loads(body or b"") == {"scope": list(gcp_token.SCOPES), "lifetime": "3600s"}
    assert all(call[1].endswith("versions/latest:access") for call in fake.calls if call[1].startswith(SECRETMANAGER))
