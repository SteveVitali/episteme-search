"""The docs-only rule of the `test` job (spec §11.6; REQ-E1-09)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.support.loader import load_script

docs_only = load_script("ops/ci/docs_only.py")


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["docs/build/LEDGER.md"], True),
        (["docs/tickets/DEFERRALS.md", "docs/adr/ADR-002-x.md", "docs/build/runs/M0.1.md"], True),
        (["docs/research/notes/x.md", "docs/design/notes/y.md"], True),
        ([], False),
        (["docs/api/v1/openapi.json"], False),
        (["docs/site/index.md"], False),
        (["docs/design/schema/0001_init.sql"], False),
        (["docs/design/capacity/assumptions.csv"], False),
        (["docs/research/data/us-outlets.csv"], False),
        (["docs/build/LEDGER.md", "es/clock.py"], False),
        (["README.md"], False),
        (["docsite/x.md"], False),
        (["uv.lock"], False),
    ],
)
def test_is_docs_only(paths: list[str], expected: bool) -> None:
    assert docs_only.is_docs_only(paths) is expected


def test_unknown_base_runs_the_job() -> None:
    assert docs_only.changed_paths("0" * 40, "abc") is None
    assert docs_only.changed_paths("", "abc") is None


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def test_main_reads_the_diff_and_writes_github_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "ci@example.invalid")
    _git(repo, "config", "user.name", "ci")
    (repo / "docs").mkdir()
    (repo / "docs" / "a.md").write_text("a\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "docs" / "a.md").write_text("b\n")
    _git(repo, "commit", "-qam", "docs")
    docs_head = _git(repo, "rev-parse", "HEAD")
    (repo / "es.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "code")
    code_head = _git(repo, "rev-parse", "HEAD")

    monkeypatch.chdir(repo)
    output = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert docs_only.main(["--base", base, "--head", docs_head]) == 0
    assert docs_only.main(["--base", base, "--head", code_head]) == 0
    assert docs_only.main(["--base", "f" * 40, "--head", code_head]) == 0  # an unknown commit: run
    assert output.read_text().splitlines() == ["docs_only=true", "docs_only=false", "docs_only=false"]
