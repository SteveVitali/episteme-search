"""Wire-shape snapshots (spec Part 11 §11.5.1 row 3; REQ-B1-07, REQ-A3-21; invariant I-11).

``docs/api/openapi-<version>.json`` is the post-processed OpenAPI document of each dated version. ``shape_breaks``
compares two documents by their wire shapes (operations, statuses, parameters, request members, response members, each
with its types, format, nullability, presence and enum), not by their text, so an additive change (a new optional
parameter, a new response member, a new endpoint, a new value of an open set) passes and anything else breaks.

``python -m tests.contract.shapes write`` (``make openapi``) records the current document as the current version's
snapshot, and refuses a breaking change: that needs a new dated version (``es/api/versioning.py``) and its own
snapshot. ``check [--base REF]`` (the ``contract`` step of ``test``) fails on a missing snapshot, a breaking or
unrecorded change, and, given the base of the change, on a snapshot committed at the base that now reads differently in
a breaking way: a snapshot is only ever extended, never rewritten.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOTS = ROOT / "docs" / "api"
_NAME = re.compile(r"^openapi-(\d{4}-\d{2}-\d{2})\.json$")
_NO_COMMIT = "0" * 40
_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

Shape = dict[str, dict[str, Any]]
_UPPER = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties")
_LOWER = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties")


def snapshot_path(version: str, root: Path = ROOT) -> Path:
    return root / "docs" / "api" / f"openapi-{version}.json"


def render(doc: dict[str, Any]) -> str:
    """The committed form: sorted keys, two-space indent, one trailing newline."""
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _resolve(doc: dict[str, Any], node: Any) -> Any:
    while isinstance(node, dict) and isinstance(node.get("$ref"), str):
        target: Any = doc
        for token in node["$ref"].removeprefix("#/").split("/"):
            target = target.get(token, {}) if isinstance(target, dict) else {}
        node = target
    return node if isinstance(node, dict) else {}


def _describe(doc: dict[str, Any], node: Any, required: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A member's descriptor and the non-null schemas to descend into."""
    node = _resolve(doc, node)
    branches = node.get("anyOf") or node.get("oneOf")
    options = [_resolve(doc, b) for b in branches] if isinstance(branches, list) else [node]
    nullable = any(o.get("type") == "null" for o in options)
    rest = [o for o in options if o.get("type") != "null"]
    types = sorted({str(o.get("type", "any")) for o in rest})
    values = [v for o in rest for v in (*o.get("enum", []), *([o["const"]] if "const" in o else []))]
    descriptor = {
        "type": types,
        "format": sorted({o["format"] for o in rest if "format" in o}),
        "nullable": nullable,
        "required": required,
        "enum": sorted({str(v) for v in values}) or None,  # a `const` is a one-value enum
        "open_set": any(o.get("x-episteme-open-set") is True for o in rest),
        "bounds": {k: o[k] for o in rest for k in (*_UPPER, *_LOWER, "pattern") if k in o},
    }
    return descriptor, rest


def _members(
    doc: dict[str, Any], node: Any, prefix: str, required: bool, stack: tuple[int, ...]
) -> Iterator[tuple[str, dict[str, Any]]]:
    descriptor, rest = _describe(doc, node, required)
    yield prefix, descriptor
    for schema in rest:
        if id(schema) in stack:  # a recursive schema: its shape is the first pass's
            continue
        inner = (*stack, id(schema))
        event = schema.get("properties", {}).get("event", {}).get("const")
        at = prefix if event is None else f"{prefix}<{event}>"  # a stream's events are told apart by name
        must = set(schema.get("required", ()))
        for name, member in schema.get("properties", {}).items():
            yield from _members(doc, member, f"{at}.{name}", name in must, inner)
        if isinstance(schema.get("items"), dict):
            yield from _members(doc, schema["items"], f"{prefix}[]", True, inner)
        if isinstance(schema.get("additionalProperties"), dict):
            yield from _members(doc, schema["additionalProperties"], f"{prefix}{{}}", True, inner)


def shape(doc: dict[str, Any]) -> Shape:
    """The wire shape: ``op``, ``status``, ``param``, ``request`` and ``response`` keys with their descriptors."""
    out: Shape = {}
    for path, item in doc.get("paths", {}).items():
        for method in (m for m in _METHODS if m in item):
            op, operation = f"{method.upper()} {path}", item[method]
            out[f"op {op}"] = {}
            for raw in operation.get("parameters", []):
                parameter = _resolve(doc, raw)
                key = f"param {op} {parameter.get('in')} {parameter.get('name')}"
                for k, v in _members(doc, parameter.get("schema", {}), "$", bool(parameter.get("required")), ()):
                    out[f"{key} {k}"] = v
            body = operation.get("requestBody")
            for media, content in ((body or {}).get("content") or {}).items():
                for k, v in _members(doc, content.get("schema"), "$", bool(body.get("required")), ()):
                    out[f"request {op} {media} {k}"] = v
            for status, response in operation.get("responses", {}).items():
                out[f"status {op} {status}"] = {}
                for media, content in (_resolve(doc, response).get("content") or {}).items():
                    for k, v in _members(doc, content.get("schema"), "$", True, ()):
                        out[f"response {op} {status} {media} {k}"] = v
    return out


def _bounds(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(tightened, loosened)``: the constraints (bounds, lengths, item counts, pattern) that now admit fewer values,
    and those that now admit more. A changed pattern is both."""
    tightened: list[str] = []
    loosened: list[str] = []
    for key in (*_UPPER, *_LOWER):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        if before is None or (after is not None and (after < before) == (key in _UPPER)):
            tightened.append(key)
        else:
            loosened.append(key)
    before, after = old.get("pattern"), new.get("pattern")
    if before != after:
        (loosened if after is None else tightened).append("pattern")
        if before is not None and after is not None:
            loosened.append("pattern")
    return tightened, loosened


def _changed(kind: str, old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """How one member changed in a breaking way. Responses: a client must still parse what it is sent, so a constraint
    may only tighten; parameters and request members: a request that was valid must stay valid, so a constraint may
    only loosen."""
    found = []
    if old["type"] != new["type"] or old["format"] != new["format"]:
        found.append(f"retyped {old['type']}{old['format'] or ''} → {new['type']}{new['format'] or ''}")
    tightened, loosened = _bounds(old["bounds"], new["bounds"])
    if kind == "response" and loosened:
        found.append(f"constraints loosened {loosened}: a client may receive values it was told it would not")
    if kind != "response" and tightened:
        found.append(f"constraints tightened {tightened}: a request that was valid may be refused")
    return found + (_response_changes(old, new) if kind == "response" else _input_changes(old, new))


def _response_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    found = []
    if old["nullable"] != new["nullable"]:
        found.append(f"nullability changed ({old['nullable']} → {new['nullable']})")
    if old["required"] and not new["required"]:
        found.append("now optional: a client may find it absent")
    if old["open_set"] != new["open_set"]:
        found.append("open-set flag changed")
    elif old["enum"] != new["enum"] and not (
        old["open_set"] and old["enum"] and new["enum"] and set(old["enum"]) <= set(new["enum"])
    ):
        found.append(f"enum changed {old['enum']} → {new['enum']} (only an open set may grow)")
    return found


def _input_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    found = []
    if old["nullable"] and not new["nullable"]:
        found.append("no longer accepts null")
    if new["required"] and not old["required"]:
        found.append("now required")
    removed = sorted(set(old["enum"] or ()) - set(new["enum"] or old["enum"] or ()))
    if removed:
        found.append(f"accepted values removed {removed}")
    if old["enum"] is None and new["enum"] is not None:
        found.append("values newly restricted")
    return found


_LAST = re.compile(r"(\.[^.\[\]{}]+|\[\]|\{\})$")


def _parent(key: str) -> str:
    """The key a new input hangs from: its operation for a parameter or a body root, else the enclosing member."""
    kind, rest = key.split(" ", 1)
    method, path, *tail = rest.split(" ")
    op = f"op {method} {path}"
    if tail[-1] == "$":
        return op
    return f"{kind} {method} {path} {' '.join(tail[:-1])} {_LAST.sub('', tail[-1])}"


def shape_breaks(old_doc: dict[str, Any], new_doc: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(breaks, additions)`` from ``old_doc`` to ``new_doc``."""
    old, new = shape(old_doc), shape(new_doc)
    breaks: list[str] = []
    additions: list[str] = []
    for key in sorted(old.keys() - new.keys()):
        kind = key.split(" ", 1)[0]
        what = {"op": "deleted operation", "status": "removed status"}.get(kind, "removed or renamed")
        breaks.append(f"{key}: {what}")
    for key in sorted(new.keys() - old.keys()):
        kind = key.split(" ", 1)[0]
        if kind in ("param", "request") and new[key]["required"] and _parent(key) in old:
            breaks.append(f"{key}: a new required input")
        else:
            additions.append(key)
    for key in sorted(old.keys() & new.keys()):
        kind = key.split(" ", 1)[0]
        if kind in ("param", "request", "response"):
            breaks += [f"{key}: {why}" for why in _changed(kind, old[key], new[key])]
    return breaks, additions


def current_document() -> tuple[str, dict[str, Any]]:
    """The current version and the application's post-processed document."""
    from es.api.app import create_app
    from es.api.versioning import VERSIONS, current_version

    return current_version(VERSIONS).version, create_app().openapi()


def snapshot_problems(versions: Sequence[str], version: str, doc: dict[str, Any], root: Path = ROOT) -> list[str]:
    """Every dated version has its snapshot, named for it; the current one records ``doc``, with no breaking and no
    unrecorded change."""
    found = [f"no snapshot {snapshot_path(v, root).name} for version {v}" for v in versions
             if not snapshot_path(v, root).is_file()]  # fmt: skip
    for path in sorted((root / "docs" / "api").glob("openapi-*.json")):
        named = _NAME.fullmatch(path.name)
        recorded = json.loads(path.read_text(encoding="utf-8")).get("info", {}).get("version")
        if named is None or recorded != named[1]:
            found.append(f"{path.name}: info.version is {recorded!r}, not the version it is named for")
    current = snapshot_path(version, root)
    if current.is_file():
        committed = json.loads(current.read_text(encoding="utf-8"))
        breaks, _ = shape_breaks(committed, doc)
        found += [f"breaking change against {current.name} (needs a new dated version and snapshot): {b}"
                  for b in breaks]  # fmt: skip
        if not breaks and render(committed) != render(doc):
            found.append(f"{current.name} does not record the current document: run `make openapi`")
    return found


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)


def history_problems(base: str, root: Path = ROOT) -> list[str]:
    """Each snapshot committed at ``base`` reads, by shape, as an extension of what it was there. One that is gone is
    allowed only as a rename: a snapshot new since ``base`` (a re-dated version, ADR-011 §4) that extends it."""
    listed = [
        n for n in _git("ls-tree", "--name-only", base, "docs/api/").stdout.split() if _NAME.fullmatch(Path(n).name)
    ]
    present = sorted(p for p in (root / "docs" / "api").glob("openapi-*.json") if _NAME.fullmatch(p.name))
    added = [p for p in present if f"docs/api/{p.name}" not in listed]
    found: list[str] = []
    for name in listed:
        before = json.loads(_git("show", f"{base}:{name}").stdout)
        head = root / name
        if not head.is_file():
            if not any(not shape_breaks(before, json.loads(p.read_text(encoding="utf-8")))[0] for p in added):
                found.append(f"{name} was deleted since {base[:7]}: a snapshot is kept, or renamed to a re-dated "
                             "version that extends it")  # fmt: skip
            continue
        breaks, _ = shape_breaks(before, json.loads(head.read_text(encoding="utf-8")))
        found += [f"{name} was rewritten since {base[:7]}, not extended: {b}" for b in breaks]
    return found


def _base_known(base: str) -> bool:
    return bool(base) and base != _NO_COMMIT and _git("cat-file", "-e", f"{base}^{{commit}}").returncode == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.contract.shapes", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("write", help="record the current document as the current version's snapshot")
    check = sub.add_parser("check", help="the snapshot checks of the `test` job")
    check.add_argument("--base", default="", help="the commit the change is compared with (history leg)")
    args = parser.parse_args(argv)
    from es.api.versioning import VERSIONS

    version, doc = current_document()
    if args.command == "write":
        path = snapshot_path(version)
        if path.is_file():
            breaks, _ = shape_breaks(json.loads(path.read_text(encoding="utf-8")), doc)
            if breaks:
                print("refused: a breaking change needs a new dated version and its snapshot:", file=sys.stderr)
                print("\n".join(f"  {b}" for b in breaks), file=sys.stderr)
                return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(doc), encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}")
        return 0
    found = snapshot_problems([v.version for v in VERSIONS], version, doc, ROOT)
    if _base_known(args.base):
        found += history_problems(args.base, ROOT)
    else:
        print("shapes: no base commit given or known; the history leg is skipped", file=sys.stderr)
    for line in found:
        print(line, file=sys.stderr)
    print(f"shapes: {'FAILED' if found else 'ok'} ({len(found)} problem(s))")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
