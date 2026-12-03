"""worksheet.py --check as a build gate (spec §10.1; REQ-D2-01). Runs on a temporary copy, never the committed files."""

from __future__ import annotations

import ast
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

from tests.support.pins import REPO_ROOT

CAPACITY = REPO_ROOT / "docs" / "design" / "capacity"


def _run(directory: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(directory / "worksheet.py"), *args], capture_output=True, text=True, check=False
    )


def _digests() -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(CAPACITY.iterdir()) if p.is_file()}


def test_check_fails_when_the_csv_changes_without_a_regenerated_output(tmp_path: Path) -> None:
    before = _digests()
    copy = tmp_path / "capacity"
    shutil.copytree(CAPACITY, copy, ignore=shutil.ignore_patterns("__pycache__"))

    assert _run(copy, "--check").returncode == 0

    csv_path = copy / "assumptions.csv"
    lines = csv_path.read_text(encoding="utf-8").splitlines(keepends=True)
    header = lines[0].rstrip("\n").split(",")
    assert header[:2] == ["name", "value"]
    # Change one input value: the first data row's value, which every reader of the worksheet consumes.
    first = lines[1].split(",")
    first[1] = str(float(first[1]) * 2 + 1)
    lines[1] = ",".join(first)
    csv_path.write_text("".join(lines), encoding="utf-8")

    stale = _run(copy, "--check")
    assert stale.returncode == 1
    assert "stale" in stale.stderr

    assert _run(copy).returncode == 0  # regenerate
    assert _run(copy, "--check").returncode == 0

    assert _digests() == before  # the committed files were never touched


def test_worksheet_imports_only_the_standard_library() -> None:
    tree = ast.parse((CAPACITY / "worksheet.py").read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module
            modules.add(node.module.split(".")[0])
    assert modules
    assert modules <= sys.stdlib_module_names, modules - sys.stdlib_module_names
