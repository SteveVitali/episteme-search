"""§11.5.1 row 3: the wire-shape snapshots (REQ-B1-07, REQ-A3-21; §1.4.4 "Additive changes").

The committed ``docs/api/openapi-<version>.json`` records the current document; every dated version has one. The
differ breaks on a removed, renamed, retyped or nullability-changed field and a deleted operation, and lets an additive
change through.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from es.api.versioning import VERSIONS
from tests.contract import shapes
from tests.support.api import fixture_app

Doc = dict[str, Any]


def test_every_dated_version_has_its_snapshot_and_the_current_one_records_the_document() -> None:
    version, doc = shapes.current_document()
    assert shapes.snapshot_problems([v.version for v in VERSIONS], version, doc) == []


def _base() -> Doc:
    """A document with a body, a path parameter, a nullable member, an open set and a closed enum to break."""
    return copy.deepcopy(fixture_app().openapi())


def _schemas(doc: Doc) -> Doc:
    schemas: Doc = doc["components"]["schemas"]
    return schemas


def _item(doc: Doc) -> Doc:
    item: Doc = _schemas(doc)["VersionItem"]["properties"]
    return item


def _required(doc: Doc, name: str) -> list[str]:
    required: list[str] = _schemas(doc)[name]["required"]
    return required


def _codes(doc: Doc) -> list[str]:
    codes: list[str] = _schemas(doc)["Notice"]["properties"]["code"]["enum"]
    return codes


def _add_required(doc: Doc, name: str) -> None:
    _schemas(doc)["MonitorBody"]["properties"][name] = {"type": "string"}
    _required(doc, "MonitorBody").append(name)


def _query(doc: Doc, name: str) -> Doc:
    parameters = doc["paths"]["/v1/monitors"]["post"]["parameters"]
    schema: Doc = next(p for p in parameters if p.get("name") == name)["schema"]
    return schema


def _body(doc: Doc) -> Doc:
    members: Doc = _schemas(doc)["MonitorBody"]["properties"]
    return members


def _rename(doc: Doc) -> None:
    _item(doc)["note"] = _item(doc).pop("notes")
    _required(doc, "VersionItem")[_required(doc, "VersionItem").index("notes")] = "note"


BREAKING: list[tuple[str, Callable[[Doc], None], str]] = [
    ("a removed field", lambda d: _item(d).pop("notes"), "$.data.versions[].notes: removed or renamed"),
    ("a renamed field", _rename, "$.data.versions[].notes: removed or renamed"),
    ("a retyped field", lambda d: _item(d)["notes"].update(type="integer"), "$.data.versions[].notes: retyped"),
    ("a reformatted field", lambda d: _item(d)["released_on"].update(format="date-time"), "released_on: retyped"),
    ("a field made nullable", lambda d: _item(d).update(notes={"anyOf": [{"type": "string"}, {"type": "null"}]}),
     "notes: nullability changed (False → True)"),
    ("a field made non-null", lambda d: _item(d).update(sunset_on={"type": "string", "format": "date"}),
     "sunset_on: nullability changed (True → False)"),
    ("a field made optional", lambda d: _required(d, "VersionItem").remove("notes"), "notes: now optional"),
    ("a deleted operation", lambda d: d["paths"].pop("/v1/versions"), "op GET /v1/versions: deleted operation"),
    ("a removed status", lambda d: d["paths"]["/v1/monitors"]["post"]["responses"].pop("201"),
     "status POST /v1/monitors 201: removed status"),
    ("an open-set value removed", lambda d: _codes(d).remove("rerank-skipped"), "code: enum changed"),
    ("a closed enum grown", lambda d: _item(d).update(notes={"type": "string", "enum": ["a"]}),
     "notes: enum changed"),
    ("a new required body member", lambda d: _add_required(d, "owner"), "$.owner: a new required input"),
    ("a body member made required", lambda d: _required(d, "MonitorBody").append("limit"), "$.limit: now required"),
    ("a removed query parameter", lambda d: d["paths"]["/v1/monitors"]["post"]["parameters"].pop(0),
     "param POST /v1/monitors query sources $: removed or renamed"),
    ("a retyped path parameter", lambda d: d["paths"]["/v1/documents/{document_id}"]["get"]["parameters"][0]
     ["schema"].update(type="integer"), "param GET /v1/documents/{document_id} path document_id $: retyped"),
    ("an array parameter's items retyped", lambda d: _query(d, "sources")["items"].update(type="integer"),
     "param POST /v1/monitors query sources $[]: retyped"),
    ("a parameter's bound tightened", lambda d: _query(d, "first").update(maximum=10),
     "query first $: constraints tightened ['maximum']"),
    ("a body member's bound tightened", lambda d: _body(d)["limit"].update(minimum=2),
     "$.limit: constraints tightened ['minimum']"),
    ("a body member's length bound added", lambda d: _body(d)["query"].update(maxProperties=3),
     "$.query: constraints tightened ['maxProperties']"),
    ("a response pattern dropped", lambda d: _schemas(d)["Freshness"]["properties"]["ingested_through"].pop("pattern"),
     "ingested_through: constraints loosened ['pattern']"),
    ("a response const changed", lambda d: _item(d).update(notes={"type": "string", "const": "x"}),
     "notes: enum changed None → ['x']"),
]  # fmt: skip

ADDITIVE: list[tuple[str, Callable[[Doc], None], str]] = [
    ("an added response field", lambda d: _item(d).update(label={"type": "string"}), "$.data.versions[].label"),
    ("an added optional parameter", lambda d: d["paths"]["/v1/monitors"]["post"]["parameters"].insert(
        0, {"name": "dry_run", "in": "query", "required": False, "schema": {"type": "boolean"}}), "query dry_run"),
    ("an added optional body member", lambda d: _schemas(d)["MonitorBody"]["properties"].update(
        tag={"type": "string"}), "$.tag"),
    ("an added operation with required inputs", lambda d: d["paths"].update(
        {"/v1/usage": {"get": {**copy.deepcopy(d["paths"]["/v1/documents/{document_id}"]["get"])}}}),
     "op GET /v1/usage"),
    ("an open-set value added", lambda d: _codes(d).append("new-code"), ""),
    ("a parameter's bound loosened", lambda d: _query(d, "first").update(maximum=50), ""),
    ("a body member's bound loosened", lambda d: _body(d)["limit"].pop("maximum"), ""),
    ("a response bound tightened", lambda d: _schemas(d)["Doc"]["properties"]["document_id"].update(maxLength=40), ""),
]  # fmt: skip


@pytest.mark.parametrize(("change", "expected"), [(c, e) for _, c, e in BREAKING], ids=[n for n, _, _ in BREAKING])
def test_a_breaking_change_fails(change: Callable[[Doc], None], expected: str) -> None:
    old, new = _base(), _base()
    change(new)
    breaks, _ = shapes.shape_breaks(old, new)
    assert any(expected in b for b in breaks), breaks


@pytest.mark.parametrize(("change", "expected"), [(c, e) for _, c, e in ADDITIVE], ids=[n for n, _, _ in ADDITIVE])
def test_an_additive_change_passes(change: Callable[[Doc], None], expected: str) -> None:
    old, new = _base(), _base()
    change(new)
    breaks, additions = shapes.shape_breaks(old, new)
    assert breaks == []
    assert any(expected in a for a in additions) or not expected


def test_an_unchanged_document_neither_breaks_nor_adds() -> None:
    assert shapes.shape_breaks(_base(), _base()) == ([], [])


def _events(doc: Doc) -> list[Doc]:
    content = doc["paths"]["/v1/ask"]["post"]["responses"]["200"]["content"]
    events: list[Doc] = content["text/event-stream"]["schema"]["items"]["oneOf"]
    return events


def test_a_streams_events_are_compared_one_by_one() -> None:
    """EP-06's stream (§1.11.3; M3.6): a member lost from one event breaks although another event has a member of the
    name, a lost event breaks, and a new event is an addition."""
    old = shapes.current_document()[1]
    lost, retyped, dropped = copy.deepcopy(old), copy.deepcopy(old), copy.deepcopy(old)
    at = "response POST /v1/ask 200 text/event-stream $[]"
    _schemas(lost)["AskSentenceEvent"]["properties"].pop("index")
    assert [b for b in shapes.shape_breaks(old, lost)[0] if b.startswith(f"{at}<sentence>.data.index")]
    _schemas(retyped)["AskTurnEvent"]["properties"]["question"]["type"] = "integer"
    breaks = shapes.shape_breaks(old, retyped)[0]
    assert len(breaks) == 1 and breaks[0].startswith(f"{at}<turn>.data.question")
    _events(dropped).pop()
    breaks, additions = shapes.shape_breaks(old, dropped)
    assert additions == [] and breaks and all(b.startswith(f"{at}<error>") for b in breaks)
    breaks, additions = shapes.shape_breaks(dropped, old)
    assert breaks == [] and additions and all(f"{at}<error>" in b for b in additions)


def _tree(tmp_path: Path, version: str, doc: Doc) -> Path:
    (tmp_path / "docs" / "api").mkdir(parents=True)
    shapes.snapshot_path(version, tmp_path).write_text(shapes.render(doc), encoding="utf-8")
    return tmp_path


def test_the_snapshot_check_fails_a_breaking_change_a_stale_snapshot_and_a_missing_version(tmp_path: Path) -> None:
    doc = _base()
    version = doc["info"]["version"]
    root = _tree(tmp_path, version, doc)
    assert shapes.snapshot_problems([version], version, doc, root) == []
    broken = copy.deepcopy(doc)
    _item(broken).pop("notes")
    found = shapes.snapshot_problems([version], version, broken, root)
    assert len(found) == 1 and "needs a new dated version and snapshot" in found[0] and "notes" in found[0]
    grown = copy.deepcopy(doc)
    _item(grown).update(label={"type": "string"})
    assert shapes.snapshot_problems([version], version, grown, root) == [
        f"openapi-{version}.json does not record the current document: run `make openapi`"
    ]
    assert shapes.snapshot_problems([version, "2027-01-15"], version, doc, root) == [
        "no snapshot openapi-2027-01-15.json for version 2027-01-15"
    ]
    mislabelled = shapes.snapshot_path("2027-01-15", root)
    mislabelled.write_text(shapes.render(doc), encoding="utf-8")
    assert f"info.version is '{version}'" in shapes.snapshot_problems([version], version, doc, root)[0]


def test_a_new_dated_version_with_its_own_snapshot_lets_a_breaking_change_through(tmp_path: Path) -> None:
    doc = _base()
    old_version, new_version = doc["info"]["version"], "2027-01-15"
    root = _tree(tmp_path, old_version, doc)
    broken = copy.deepcopy(doc)
    _item(broken).pop("notes")
    broken["info"]["version"] = new_version
    shapes.snapshot_path(new_version, root).write_text(shapes.render(broken), encoding="utf-8")
    assert shapes.snapshot_problems([old_version, new_version], new_version, broken, root) == []


def test_make_openapi_writes_an_additive_change_and_refuses_a_breaking_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = _base()
    version = doc["info"]["version"]
    root = _tree(tmp_path, version, doc)
    monkeypatch.setattr(shapes, "ROOT", root)
    monkeypatch.setattr(shapes, "snapshot_path", lambda v, r=root: r / "docs" / "api" / f"openapi-{v}.json")
    grown = copy.deepcopy(doc)
    _item(grown).update(label={"type": "string"})
    monkeypatch.setattr(shapes, "current_document", lambda: (version, grown))
    assert shapes.main(["write"]) == 0
    assert json.loads(shapes.snapshot_path(version).read_text(encoding="utf-8")) == grown
    broken = copy.deepcopy(grown)
    _item(broken).pop("notes")
    monkeypatch.setattr(shapes, "current_document", lambda: (version, broken))
    assert shapes.main(["write"]) == 1
    assert "needs a new dated version" in capsys.readouterr().err
    assert json.loads(shapes.snapshot_path(version).read_text(encoding="utf-8")) == grown  # left as it was


def test_the_history_leg_fails_a_snapshot_rewritten_since_the_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A snapshot committed at the base may only be extended: rewriting it to match a breaking change fails."""
    import subprocess

    doc = _base()
    version = doc["info"]["version"]
    root = _tree(tmp_path, version, doc)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    base = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(shapes, "ROOT", root)
    assert shapes.history_problems(base, root) == []
    rewritten = copy.deepcopy(doc)
    _item(rewritten).pop("notes")
    shapes.snapshot_path(version, root).write_text(shapes.render(rewritten), encoding="utf-8")
    found = shapes.history_problems(base, root)
    assert len(found) == 1 and "was rewritten since" in found[0] and "notes: removed or renamed" in found[0]
    extended = copy.deepcopy(doc)
    _item(extended).update(label={"type": "string"})
    shapes.snapshot_path(version, root).write_text(shapes.render(extended), encoding="utf-8")
    assert shapes.history_problems(base, root) == []


def test_the_history_leg_fails_a_deleted_snapshot_and_passes_a_re_dated_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A snapshot committed at the base may not vanish; renamed to a re-dated version that extends it, it may."""
    import subprocess

    doc = _base()
    version = doc["info"]["version"]
    root = _tree(tmp_path, version, doc)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    base = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(shapes, "ROOT", root)
    shapes.snapshot_path(version, root).unlink()
    found = shapes.history_problems(base, root)
    assert len(found) == 1 and "was deleted since" in found[0]
    broken = copy.deepcopy(doc)
    _item(broken).pop("notes")
    shapes.snapshot_path("2027-01-15", root).write_text(shapes.render(broken), encoding="utf-8")
    assert shapes.history_problems(base, root) == found  # a re-dated snapshot that breaks is no rename
    shapes.snapshot_path("2027-01-15", root).write_text(shapes.render(doc), encoding="utf-8")
    assert shapes.history_problems(base, root) == []


def test_the_check_command_runs_the_history_leg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``make contract``'s command, end to end: the regenerated document matches its snapshot, but the snapshot was
    rewritten since the base, so the check fails; with no known base the history leg is skipped and it passes."""
    import subprocess

    doc = _base()
    version = doc["info"]["version"]
    root = _tree(tmp_path, version, doc)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    base = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    rewritten = copy.deepcopy(doc)
    _item(rewritten).pop("notes")
    shapes.snapshot_path(version, root).write_text(shapes.render(rewritten), encoding="utf-8")
    monkeypatch.setattr(shapes, "ROOT", root)
    monkeypatch.setattr(shapes, "current_document", lambda: (version, rewritten))
    monkeypatch.setattr("es.api.versioning.VERSIONS", [type("V", (), {"version": version})()])
    assert shapes.main(["check", "--base", base]) == 1
    assert "was rewritten since" in capsys.readouterr().err
    assert shapes.main(["check", "--base", ""]) == 0
