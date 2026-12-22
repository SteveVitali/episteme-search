"""The in-process secret-file reader (spec Part 09 §9.8 "Delivery"; I-8; M1.2a deliverable 7, AC-9)."""

from __future__ import annotations

import builtins
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from es.api.app import API_POOL_MAX, API_POOL_MIN, COOKIE_KEY_FILE, IDENTITY_KEY_FILE, production_app
from es.config.secrets import (
    CONTAINER_SECRETS_DIR,
    SECRET_FILES,
    SecretFiles,
    SecretMissingError,
    database_conninfo,
    test_value,
)
from es.config.settings import Settings
from es.console.legal import INVENTED_VALUES
from es.monitors.cursor import CURSOR_KEY_FILE
from es.monitors.secrets import MASTER_FILE
from tests.lint.harness import RULES
from tests.support.pins import REPO_ROOT

IP_KEY = "es-app-keys.ip_key"


def _rule(rule_id: str) -> Any:
    return next(r for r in RULES if r.id == rule_id).check


def _settings(mode: str) -> Settings:
    return Settings(database_url="postgresql://es_api@127.0.0.1:1/es", mode=mode)


@pytest.mark.parametrize("mode", ["production", "drill"])
def test_a_member_file_is_read_as_its_own_file(tmp_path: Path, mode: str) -> None:
    (tmp_path / IP_KEY).write_bytes(b"member-ip\n")
    (tmp_path / "es-app-keys.cookie_key").write_bytes(b"member-cookie")
    (tmp_path / "es-app-keys").write_bytes(b"a bundle the reader never opens")
    files = SecretFiles(mode, tmp_path)
    assert files.require(IP_KEY) == b"member-ip"  # the trailing newline is not part of the key
    assert files.require("es-app-keys.cookie_key") == b"member-cookie"
    with pytest.raises(KeyError, match="path table"):
        files.require("es-app-keys")  # the bundle is no file of the table: members are read one by one


@pytest.mark.parametrize("mode", ["production", "drill"])
def test_an_absent_or_empty_required_file_refuses_outside_test_mode(tmp_path: Path, mode: str) -> None:
    files = SecretFiles(mode, tmp_path)
    with pytest.raises(SecretMissingError, match=IP_KEY):
        files.require(IP_KEY)
    (tmp_path / IP_KEY).write_bytes(b"\n")
    with pytest.raises(SecretMissingError):
        files.require(IP_KEY)
    assert files.optional(IP_KEY) is None


def test_the_api_refuses_to_start_without_ip_key_outside_test_mode(tmp_path: Path) -> None:
    for mode in ("production", "drill"):
        with pytest.raises(SecretMissingError, match=IP_KEY):
            production_app(_settings(mode), SecretFiles(mode, tmp_path))
    (tmp_path / IP_KEY).write_bytes(b"k" * 32)
    with pytest.raises(SecretMissingError, match=MASTER_FILE):  # M4a.1: the webhook master, its own member file
        production_app(_settings("production"), SecretFiles("production", tmp_path))
    (tmp_path / MASTER_FILE).write_bytes(b"m" * 32)
    with pytest.raises(SecretMissingError, match=CURSOR_KEY_FILE):  # M4a.2: cursor_key, its own member file
        production_app(_settings("production"), SecretFiles("production", tmp_path))
    (tmp_path / CURSOR_KEY_FILE).write_bytes(b"c" * 32)
    with pytest.raises(SecretMissingError, match=COOKIE_KEY_FILE):  # M4b.1: the console's keys, each its own file
        production_app(_settings("production"), SecretFiles("production", tmp_path))
    (tmp_path / COOKIE_KEY_FILE).write_bytes(b"o" * 32)
    with pytest.raises(SecretMissingError, match=IDENTITY_KEY_FILE):
        production_app(_settings("production"), SecretFiles("production", tmp_path))
    (tmp_path / IDENTITY_KEY_FILE).write_bytes(b"i" * 32)
    with pytest.raises(SecretMissingError, match="es-legal"):  # M4b.4: §8.10's placeholders, REQ-C6-27
        production_app(_settings("production"), SecretFiles("production", tmp_path))
    (tmp_path / "es-legal").write_text(json.dumps(INVENTED_VALUES))
    app = production_app(_settings("production"), SecretFiles("production", tmp_path))
    assert app.state.es.console.legal_values == INVENTED_VALUES
    assert app.state.es.ip_key == b"k" * 32
    console = app.state.es.console  # M4b.1: es-github-oauth is read at the first sign-in, not at the start
    assert (console.cookie_key, console.identity_key, console.ip_key) == (b"o" * 32, b"i" * 32, b"k" * 32)
    assert console._client is None
    pool = app.state.es.keys.pool  # two kept open: a hybrid search's legs run in parallel on a quiet worker (M1.6a)
    assert (pool.min_size, pool.max_size) == (API_POOL_MIN, API_POOL_MAX) and API_POOL_MIN >= 2


def test_the_api_entry_refuses_to_start_without_its_secret(tmp_path: Path) -> None:
    """The service entry itself, as Compose starts it: production mode and an empty secret directory."""
    code = "import es.api; es.api.app"
    env = {**os.environ, "ES_MODE": "production", "ES_DATABASE_URL": "postgresql://es_api@127.0.0.1:1/es",
           "ES_SECRETS_DIR": str(tmp_path)}  # fmt: skip
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60, check=False
    )
    assert proc.returncode != 0
    assert "SecretMissingError" in proc.stderr and IP_KEY in proc.stderr


def test_the_worker_refuses_to_start_without_the_master_or_cursor_key_outside_test_mode(tmp_path: Path) -> None:
    """M4a.4 (§9.8; ADR-064): the slots sign with the master and seal ``resume_after`` with ``cursor_key``; the
    worker's entry point names the missing file and exits 2 before the loop starts."""
    from es.worker.__main__ import deliveries

    for mode in ("production", "drill"):
        with pytest.raises(SecretMissingError, match=MASTER_FILE):
            deliveries(SecretFiles(mode, tmp_path))
    (tmp_path / MASTER_FILE).write_bytes(b"m" * 32)
    with pytest.raises(SecretMissingError, match=CURSOR_KEY_FILE):
        deliveries(SecretFiles("production", tmp_path))
    (tmp_path / CURSOR_KEY_FILE).write_bytes(b"c" * 32)
    assert callable(deliveries(SecretFiles("production", tmp_path)))
    assert callable(deliveries(SecretFiles("test", tmp_path / "absent")))  # test mode: the fixed test values


def test_the_start_command_refuses_before_uvicorn_forks_its_workers(tmp_path: Path) -> None:
    """``python -m es.api`` as Compose runs it, production mode, an empty secret directory: the process exits at once
    with the secret named. Found only inside uvicorn's workers, the error would be restarted forever instead."""
    env = {**os.environ, "ES_MODE": "production", "ES_DATABASE_URL": "postgresql://es_api@127.0.0.1:1/es",
           "ES_SECRETS_DIR": str(tmp_path)}  # fmt: skip
    proc = subprocess.run(
        [sys.executable, "-m", "es.api"], capture_output=True, text=True, env=env, timeout=60, check=False,
        cwd=REPO_ROOT,
    )  # fmt: skip
    assert proc.returncode == 2, proc.stderr
    assert IP_KEY in proc.stderr and "Uvicorn running" not in proc.stderr and "Started" not in proc.stderr
    no_url = {k: v for k, v in env.items() if k != "ES_DATABASE_URL"}
    assert subprocess.run([sys.executable, "-m", "es.api"], env=no_url, capture_output=True, timeout=60,
                          check=False, cwd=REPO_ROOT).returncode == 2  # fmt: skip


def test_the_test_mode_stand_in_answers_and_never_opens_a_file(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    real_open, real_io_open = builtins.open, io.open
    real_os_open = os.open

    def spy(file: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    def os_spy(path: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(str(path))
        return real_os_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    monkeypatch.setattr(os, "open", os_spy)
    monkeypatch.setattr(Path, "read_bytes", lambda self: opened.append(str(self)) or b"")  # type: ignore[func-returns-value]
    files = SecretFiles("test", Path("/nonexistent/secrets"))
    values = {name: files.require(name) for name in SECRET_FILES}
    assert opened == []
    assert values[IP_KEY] == test_value(IP_KEY) == SecretFiles("test").require(IP_KEY)  # fixed across instances
    assert len(set(values.values())) == len(values)  # one value per name
    assert files.optional("es-db") == test_value("es-db")
    monkeypatch.undo()
    assert real_open is builtins.open and real_io_open is io.open


def test_the_directory_comes_from_es_secrets_dir_or_the_container_mount() -> None:
    assert (
        SecretFiles.from_settings(_settings("production"), {}).directory
        == CONTAINER_SECRETS_DIR
        == Path("/run/secrets")
    )
    assert SecretFiles.from_settings(_settings("production"), {"ES_SECRETS_DIR": "/x"}).directory == Path("/x")
    with pytest.raises(ValueError, match="mode"):
        SecretFiles("staging")


def test_the_database_password_comes_from_es_db_and_never_from_the_environment(tmp_path: Path) -> None:
    settings = _settings("production")
    assert database_conninfo(settings, SecretFiles("production", tmp_path)) == settings.database_url
    (tmp_path / "es-db").write_bytes(b"pw-from-file\n")
    conninfo = database_conninfo(settings, SecretFiles("production", tmp_path))
    assert "password=pw-from-file" in conninfo and "user=es_api" in conninfo


def test_the_path_table_is_section_9_8s() -> None:
    """Every in-container file of §9.8 with its consumers; extract gets none (the host side, M4c.3a, matches it)."""
    members = {"cookie_key", "ip_key", "identity_key", "webhook_master", "cursor_key", "probe_key"}
    assert set(SECRET_FILES) == {"es-anthropic", "es-voyage", "es-github-oauth", "es-db", "es-legal"} | {
        f"es-app-keys.{m}" for m in members
    }
    assert all("extract" not in f.consumers for f in SECRET_FILES.values())
    assert SECRET_FILES["es-voyage"].consumers == ("api", "worker")
    assert SECRET_FILES["es-app-keys.webhook_master"].consumers == ("api", "worker")
    assert SECRET_FILES["es-app-keys.cursor_key"].consumers == ("api", "worker")  # ADR-064: resume_after in deliveries
    assert SECRET_FILES["es-anthropic"].consumers == ("api",)  # the worker holds no Anthropic key


def test_no_product_code_reads_a_secret_from_the_environment() -> None:
    assert _rule("secret-env")(REPO_ROOT) == []
    assert _rule("secret-reader")(REPO_ROOT) == []


def test_the_secret_lints_catch_a_planted_reader(tmp_path: Path) -> None:
    pkg = tmp_path / "es" / "vendors"
    pkg.mkdir(parents=True)
    (pkg / "leaky.py").write_text(
        "import os\nfrom os import environ\n"
        "a = os.environ['ES_VOYAGE_KEY']\nb = os.getenv('GITHUB_TOKEN')\nc = environ.get('DB_PASSWORD')\n"
        "d = os.environ.get('ES_MODE')\ne = open('/run/secrets/es-voyage').read()\n"
    )
    env = _rule("secret-env")(tmp_path)
    assert sorted(v.line for v in env) == [3, 4, 5]  # ES_MODE is no secret
    reader = _rule("secret-reader")(tmp_path)
    assert [v.line for v in reader] == [7]
