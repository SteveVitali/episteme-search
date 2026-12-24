"""The grep test over `ops/infra/` and its stack files (REQ-D1-01; I-8, K13; M4c.1 AC-7, AC-9): no credential, no
secret value, no committed project or billing id, no third-party edge-network resource or token; the stack files
stay out of git; the mock suite needs no credential and runs under the socket guard; the image excludes the program."""

from __future__ import annotations

import ast
import re
import socket
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

from tests.support.infra import recorded
from tests.support.netguard import SocketBlockedError
from tests.support.pins import REPO_ROOT

INFRA = REPO_ROOT / "ops" / "infra"
# Credential and key shapes, a billing account id, and the edge networks the decomposition rules out (pieces
# joined, so this file does not itself match).
CREDENTIAL = re.compile(
    "|".join(
        [
            "-----BEGIN [A-Z ]*PRIVATE" + " KEY",
            '"type": *"service_' + 'account"',
            "private_key" + "_id",
            "AIza" + "[0-9A-Za-z_-]{35}",
            "ya29" + r"\.",
            "gh[pousr]_" + "[0-9A-Za-z]{30,}",
            "github_pat" + "_",
            "sk-ant" + "-",
            "GOOGLE_APPLICATION" + "_CREDENTIALS",
            "credentials" + "_json",
            "secret_data",
            "SecretVersion" + r"\(",
        ]
    ),
)
BILLING_ID = re.compile("[0-9A-F]{6}" + "-[0-9A-F]{6}" * 2)
EDGE = re.compile("|".join(["cloud" + "flare", "fast" + "ly", "aka" + "mai", "bunny" + "cdn", "Cloud" + "front",
                            "cdn" + "_token", "CDN" + "_API"]), re.IGNORECASE)  # fmt: skip


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def _ignored(paths: list[Path]) -> set[Path]:
    """The paths git ignores, among those inside this checkout (a planted tree elsewhere is never ignored)."""
    inside = [str(p) for p in paths if p.is_relative_to(REPO_ROOT)]
    listed = subprocess.run(["git", "check-ignore", "-z", "--stdin"], cwd=REPO_ROOT, input="\0".join(inside),
                            capture_output=True, text=True, check=False).stdout  # fmt: skip
    return {Path(name) for name in listed.split("\0") if name}


def violations(root: Path, ignored: set[Path] | None = None) -> list[str]:
    found = []
    files = _files(root)
    if ignored is None:
        ignored = _ignored(files)
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root)
        # A git-ignored stack file is where the billing account id goes (es_infra.settings), so only the files git
        # would publish are held to its absence; no file may hold a credential (M4c.9a: the operator's stack file
        # exists on the machine that runs `pulumi` since HUMAN-H18).
        checks = [(CREDENTIAL, "credential"), (EDGE, "edge network")]
        if path not in ignored:
            checks.append((BILLING_ID, "billing id"))
        for pattern, what in checks:
            if pattern.search(text):
                found.append(f"{rel}: {what}")
        if path.suffix == ".py":
            for node in ast.walk(ast.parse(text)):
                # A project id is the stack's, never a literal: no `project="..."` and no long numeric id literal.
                if isinstance(node, ast.keyword) and node.arg == "project" and isinstance(node.value, ast.Constant):
                    found.append(f"{rel}:{node.lineno}: literal project")
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and re.fullmatch(r"\d{6,}", node.value)
                ):
                    found.append(f"{rel}:{node.lineno}: numeric id")
    return found


def test_the_program_and_its_stack_files_hold_no_credential_id_or_edge_resource() -> None:
    assert _files(INFRA), "ops/infra/ is empty"
    assert violations(INFRA) == []


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Pulumi.prod.yaml", "config:\n  es-infra:billingAccount: " + "0A1B2C-3D4E5F-6A7B8C\n"),
        ("key.json", '{"type": "service_' + 'account", "private_key' + '_id": "x"}'),
        ("es_infra/edge.py", "import pulumi_cloud" + "flare\n"),
        ("es_infra/x.py", "gcp.compute.Network('n', project='es-real-" + "project')\n"),
        ("es_infra/y.py", "ID = '" + "1234567" + "'\n"),
    ],
)
def test_a_planted_credential_id_or_edge_resource_is_found(tmp_path: Path, name: str, text: str) -> None:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert violations(tmp_path)


def test_an_ignored_stack_file_may_hold_the_billing_id_but_never_a_credential(tmp_path: Path) -> None:
    stack = tmp_path / "Pulumi.prod.yaml"
    stack.write_text("config:\n  es-infra:billingAccount: " + "0A1B2C-3D4E5F-6A7B8C\n", encoding="utf-8")
    assert violations(tmp_path, ignored={stack}) == []
    stack.write_text(stack.read_text(encoding="utf-8") + "  key: " + "sk-ant" + "-x\n", encoding="utf-8")
    assert violations(tmp_path, ignored={stack}) == ["Pulumi.prod.yaml: credential"]


def test_stack_files_are_ignored_and_only_the_project_file_is_tracked() -> None:
    ignored = subprocess.run(["git", "check-ignore", "-q", "ops/infra/Pulumi.prod.yaml"], cwd=REPO_ROOT, check=False)
    assert ignored.returncode == 0
    tracked = subprocess.run(["git", "check-ignore", "-q", "ops/infra/Pulumi.yaml"], cwd=REPO_ROOT, check=False)
    assert tracked.returncode == 1
    # Only an ignored stack file is spared the billing-id check above; the program's files never are.
    assert _ignored([INFRA / "Pulumi.prod.yaml", INFRA / "Pulumi.yaml", INFRA / "es_infra" / "base.py"]) == {
        INFRA / "Pulumi.prod.yaml"
    }


def test_the_pulumi_runtime_runs_from_the_locked_venv_with_the_pip_its_toolchain_needs() -> None:
    """M4c.9a (ADR-082): `toolchain: pip` lists the venv's packages with `python -m pip list`, and uv builds no venv
    with pip in it, so `pip` is pinned in the `ops` extra and locked; `make sync` (exact) then keeps it."""
    project = yaml.safe_load((INFRA / "Pulumi.yaml").read_text(encoding="utf-8"))
    assert project["runtime"]["options"] == {"toolchain": "pip", "virtualenv": "../../.venv"}
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    (pin,) = [d for d in pyproject["project"]["optional-dependencies"]["ops"] if d.startswith("pip==")]
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    (locked,) = [p for p in lock["package"] if p["name"] == "pip"]
    assert pin == f"pip=={locked['version']}" and locked["wheels"]
    sync = re.search(r"^sync:\n\t(.+)$", (REPO_ROOT / "Makefile").read_text(encoding="utf-8"), re.MULTILINE)
    assert sync and "--locked" in sync[1] and "--extra ops" in sync[1]


def test_the_mock_suite_runs_under_the_socket_guard_with_no_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CREDENTIALS", "CLOUDSDK_AUTH_ACCESS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SocketBlockedError):
        socket.create_connection(("compute.googleapis.com", 443), timeout=1)
    assert len(list(recorded())) > 50  # the whole program registered with no engine, provider or network


def test_the_app_image_never_takes_ops_infra() -> None:
    allowed = [line.strip() for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()]
    # §9.9 later adds `ops/vm/` to the image (M4c.4b); `ops/infra/`, and `ops/` as a whole, never enter it.
    assert not [line for line in allowed if line.startswith("!") and line[1:].rstrip("/*") in {"ops", "ops/infra"}]
    assert not [line for line in allowed if line.startswith("!ops/infra")]
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert not re.search(r"^COPY\s+(\S+\s+)*ops/?(infra/?)?\s", dockerfile, re.MULTILINE)
