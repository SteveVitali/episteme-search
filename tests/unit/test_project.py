"""The project and its lock (spec §11.3; REQ-E1-02): one Python 3.14 project, hash-locked, the baseline pins."""

from __future__ import annotations

import re
import sys
import tomllib
from typing import Any

from tests.support.pins import REPO_ROOT

SPEC = REPO_ROOT / "docs" / "episteme-search-spec.md"


def _pyproject() -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _lock() -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))


def _locked_versions() -> dict[str, str]:
    return {p["name"]: p["version"] for p in _lock()["package"]}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def test_interpreter_is_3_14() -> None:
    assert sys.version_info[:2] == (3, 14)
    assert (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip() == "3.14"
    assert _pyproject()["project"]["requires-python"] == "==3.14.*"
    assert _lock()["requires-python"] == "==3.14.*"


def test_extras_are_dev_eval_ops() -> None:
    assert set(_pyproject()["project"]["optional-dependencies"]) == {"dev", "eval", "ops"}


def test_every_lock_entry_is_hashed() -> None:
    packages = [p for p in _lock()["package"] if "virtual" not in p["source"] and "editable" not in p["source"]]
    assert packages, "the lock holds no third-party package"
    for package in packages:
        artifacts = [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]
        assert artifacts, f"{package['name']} has no artifact in the lock"
        for artifact in artifacts:
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", artifact.get("hash", "")), (package["name"], artifact)


def test_the_project_itself_is_virtual() -> None:
    """Nothing is built from this tree, so no unlocked build backend runs (ADR-002)."""
    assert _pyproject()["tool"]["uv"]["package"] is False
    root = next(p for p in _lock()["package"] if p["name"] == "episteme-search")
    assert root["source"] == {"virtual": "."}


def test_direct_dependencies_are_exact_pins_matching_the_lock() -> None:
    project = _pyproject()["project"]
    requirements = list(project["dependencies"])
    for extra in project["optional-dependencies"].values():
        requirements.extend(extra)
    locked = _locked_versions()
    for requirement in requirements:
        match = re.fullmatch(r"([A-Za-z0-9_.\-]+)(\[[^\]]+\])?==([^\s;]+)", requirement)
        assert match, f"not an exact pin: {requirement}"
        name, version = _norm(match.group(1)), match.group(3)
        assert locked.get(name) == version, (name, version, locked.get(name))


def _baseline_from_spec() -> dict[str, str]:
    """The pins of §11.3's "Lock baseline" table, read from the spec (the spec is the source of these numbers)."""
    text = SPEC.read_text(encoding="utf-8")
    section = text.split("**Lock baseline**", 1)[1].split("Where another part pins a version", 1)[0]
    pins: dict[str, str] = {}
    for row in re.findall(r"^\| (?:product|eval|ops|dev) \| (.+) \|$", section, flags=re.MULTILINE):
        for item in row.split(";", 1)[0].split(", "):  # the eval row ends with a note after ";"
            match = re.fullmatch(r"([a-z][a-z0-9\-]*) (\d+(?:\.\d+)+)(?: \(binary\))?", item.strip())
            assert match, f"unparsed baseline item: {item!r}"
            pins[_norm(match.group(1))] = match.group(2)
    return pins


def test_lock_holds_the_spec_baseline() -> None:
    baseline = _baseline_from_spec()
    assert len(baseline) == 27, baseline  # the table names 27 packages
    locked = _locked_versions()
    mismatched = {
        name: (version, locked.get(name)) for name, version in baseline.items() if locked.get(name) != version
    }
    assert not mismatched


def test_google_genai_is_in_no_dependency_set_and_not_locked() -> None:
    """Q-104 (§10.15, §11.3; Appendix G's M0.1 wheel item is void): Google's SDK left evaluation, so neither the
    project's dependency sets nor the lock hold it, or the packages only it needed."""
    project = _pyproject()["project"]
    extras = project["optional-dependencies"].values()
    requirements = [*project["dependencies"], *(r for extra in extras for r in extra)]
    assert not [r for r in requirements if _norm(re.split(r"[=<>\[;]", r, maxsplit=1)[0]) == "google-genai"]
    locked = {_norm(p["name"]) for p in _lock()["package"]}
    assert not locked & {"google-genai", "google-generativeai"}
