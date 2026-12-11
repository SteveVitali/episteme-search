"""The evaluation rows of the one lint harness (spec Part 10 §10.6, §10.15; Part 11 §11.3).

``check_eval_text`` (REQ-D3-02): no article text, HTML or headline under ``eval/`` (the working tree the ``test`` job
checks out). Only the kinds of file it can read are allowed there (Python, the data suffixes, Markdown, ``.gitkeep``,
and the recordings' ``.npz``); any other suffix, and any other file that is not UTF-8 (a compressed or binary file),
is refused. An ``.npz`` (the CI recordings' float16 vectors, §10.12; M1.9) is read without pickles and must have the
recordings' one shape: exactly ``keys`` (sha256 replay keys), ``kinds`` (``document`` or ``query``) and ``vectors``
(float16 rows), so no member can carry text as bytes, numbers or words. It refuses HTML markup and
HTML files anywhere under ``eval/``; in data files (JSON, JSON Lines, CSV, TSV, TOML, YAML) a field named for article
text; and in JSON, JSON Lines, CSV and TSV values, a run of prose (25 or more words, nearly all of them plain words).
In the authored-query files (``eval/golden/*.jsonl``) an item's own ``text``, ``narrative`` and ``settlement`` are
authored, so those three top-level fields are exempt; everything else in them, ``labels`` included, is scanned.
Reports (``*.md``) are prose by nature and carry numbers and labels only (§10.14); they are checked for markup, not
for prose.

``check_eval_keys`` (REQ-D3-08, REQ-F3-17; I-8): no judge or labeler key, by name or by value shape, in the workflows,
the Compose files or ``ops/infra/`` (empty until M4c.1). Evaluation keys live in the operator's local environment file
only (§10.15 "Keys").
"""

from __future__ import annotations

import csv
import io
import json
import re
import tomllib
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from tests.lint.harness import Violation

__all__ = ["check_eval_keys", "check_eval_text"]

_SKIP = frozenset({"__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"})
# Fields that hold a document's words. "text" is an authored query's field, allowed only in authored-query files.
TEXT_FIELDS = frozenset(
    {
        "headline", "title", "body", "body_text", "article_text", "text", "content", "description",
        "publisher_description", "lede", "html", "snippet", "teaser", "summary_text",
    }
)  # fmt: skip
# Article markup: a closing tag, a tag with an attribute, or a structural tag. A bare "<a>" or "<p>" is how the spec
# writes a placeholder ("consensus:<a>+<b>"), so those two count only closed or with attributes.
_TAGS = r"html|head|body|p|div|article|section|span|a|h[1-6]|script|style|meta|title|br|img|li|ul|table"
_STRUCTURAL = r"html|head|body|div|article|section|span|h[1-6]|script|style|meta|title|br|img|li|ul|table"
_HTML_TAG = re.compile(
    rf"</\s*({_TAGS})\s*>|<\s*({_TAGS})\s+[a-z-]+\s*=|<\s*({_STRUCTURAL})(\s[^<>]*)?/?\s*>", re.IGNORECASE
)
_HTML_SUFFIXES = frozenset({".html", ".htm", ".xhtml", ".xml"})
_DATA_SUFFIXES = frozenset({".json", ".jsonl", ".csv", ".tsv", ".toml", ".yaml", ".yml"})
_PROSE_SUFFIXES = frozenset({".json", ".jsonl", ".csv", ".tsv"})
_READABLE_SUFFIXES = _DATA_SUFFIXES | {".py", ".md"}
_READABLE_NAMES = frozenset({".gitkeep"})
_NPZ_KEY = re.compile(r"[0-9a-f]{64}")  # a replay key (sha256)
_NPZ_KINDS = frozenset({"document", "query"})


def _npz_problem(data: Any) -> str | None:
    """The recordings' one shape (``es_eval.recordings.write_vectors``): exactly ``keys`` (sha256 replay keys),
    ``kinds`` (``document`` or ``query``) and ``vectors`` (float16, one row a key); anything else may carry text."""
    if sorted(data.files) != ["keys", "kinds", "vectors"]:
        return f"members {sorted(data.files)}, not exactly keys, kinds and vectors"
    keys, kinds, vectors = data["keys"], data["kinds"], data["vectors"]
    if keys.dtype.kind != "U" or keys.ndim != 1 or not all(_NPZ_KEY.fullmatch(str(k)) for k in keys):
        return "keys that are not sha256 replay keys"
    if kinds.dtype.kind != "U" or kinds.shape != keys.shape or not {str(k) for k in kinds} <= _NPZ_KINDS:
        return "kinds other than document and query"
    if vectors.dtype != "float16" or vectors.ndim != 2 or vectors.shape[0] != keys.shape[0]:
        return "vectors that are not float16 rows, one a key"
    return None


def _check_npz(rel: str, path: Path) -> Iterator[Violation]:
    """The recordings' arrays, read without pickles, in their one shape (:func:`_npz_problem`); a pickle, an object
    array, another member or any other string fails."""
    import numpy as np  # only the recordings need it

    try:
        with np.load(path, allow_pickle=False) as data:
            problem = _npz_problem(data)
    except ValueError, OSError, zipfile.BadZipFile:
        problem = "a file the scan cannot read without pickles (REQ-D3-02)"
    if problem is not None:
        yield Violation(rel, 0, "eval-text", f"an .npz recording with {problem}")


# An authored item's own words: the query, its narrative and an operator's settlement (eval/es_eval/golden.py).
_AUTHORED_PATHS = frozenset({".text", ".narrative", ".settlement"})
_PLAIN_WORD = re.compile(r"[A-Za-z][a-z]*(['\u2019][a-z]+)?[.,;:!?)\"\u201d]?|[\"\u201c(]?[A-Za-z][a-z]*")
PROSE_MIN_WORDS = 25
PROSE_WORD_SHARE = 0.8


def _files(root: Path, top: str) -> Iterator[Path]:
    base = root / top
    if not base.exists():
        return
    for path in sorted(base.rglob("*")):
        if path.is_file() and not any(part in _SKIP for part in path.relative_to(root).parts):
            yield path


def _authored_query_file(rel: str) -> bool:
    return rel.startswith("eval/golden/") and rel.endswith(".jsonl")


def is_prose(value: str) -> bool:
    tokens = value.split()
    if len(tokens) < PROSE_MIN_WORDS:
        return False
    return sum(1 for token in tokens if _PLAIN_WORD.fullmatch(token)) >= PROSE_WORD_SHARE * len(tokens)


def _walk(value: Any, path: str = "") -> Iterator[tuple[str, str | None, Any]]:
    """(path, key, value) for every node of parsed data."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield f"{path}.{key}", str(key), child
            yield from _walk(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield f"{path}[{index}]", None, child
            yield from _walk(child, f"{path}[{index}]")


def _parse(path: Path, text: str) -> list[Any]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return [json.loads(text)]
    if suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if suffix == ".toml":
        return [tomllib.loads(text)]
    if suffix in (".yaml", ".yml"):
        return list(yaml.safe_load_all(text))
    delimiter = "\t" if suffix == ".tsv" else ","
    return [list(csv.DictReader(io.StringIO(text), delimiter=delimiter))]


def _check_data(rel: str, path: Path, text: str) -> Iterator[Violation]:
    """A data file's fields and values: a field named for article text, or a run of prose."""
    suffix = path.suffix.lower()
    authored = _authored_query_file(rel)
    try:
        documents = _parse(path, text)
    except (ValueError, yaml.YAMLError, csv.Error) as exc:
        yield Violation(rel, 0, "eval-text", f"unparseable data file: {exc}")
        return
    for document in documents:
        for where, key, value in _walk(document):
            if authored and where in _AUTHORED_PATHS:
                continue
            if key is not None and key.lower() in TEXT_FIELDS:
                yield Violation(rel, 0, "eval-text", f"{where}: a field for article text (REQ-D3-02)")
            elif suffix in _PROSE_SUFFIXES and isinstance(value, str) and is_prose(value):
                yield Violation(rel, 0, "eval-text", f"{where}: a run of prose (REQ-D3-02)")


def _check_file(root: Path, path: Path) -> Iterator[Violation]:
    rel = path.relative_to(root).as_posix()
    suffix = path.suffix.lower()
    if suffix in _HTML_SUFFIXES:
        yield Violation(rel, 0, "eval-text", "an HTML or XML file under eval/ (REQ-D3-02)")
        return
    if suffix == ".npz":
        yield from _check_npz(rel, path)
        return
    if suffix not in _READABLE_SUFFIXES and path.name not in _READABLE_NAMES:
        yield Violation(rel, 0, "eval-text", f"a {suffix or 'suffix-less'} file the scan cannot read")
        return
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        yield Violation(rel, 0, "eval-text", "a binary or compressed file under eval/ (REQ-D3-02)")
        return
    for number, line in enumerate(text.splitlines(), start=1):
        if _HTML_TAG.search(line):
            yield Violation(rel, number, "eval-text", "HTML markup under eval/ (REQ-D3-02)")
    if suffix in _DATA_SUFFIXES:
        yield from _check_data(rel, path, text)


def check_eval_text(root: Path) -> list[Violation]:
    return [violation for path in _files(root, "eval") for violation in _check_file(root, path)]


# Names of judge and labeler keys (and the SDKs' default variables, which would hold one), and the shapes of their
# values. The product's own secrets are files named es-anthropic and es-voyage (Part 09 §9.8), never variables. Google's
# names and key shape stay refused although Google is not called (Q-104), as xAI's do: a refusal is never dropped (I-8).
KEY_NAME = re.compile(
    r"\b(ES_EVAL_[A-Z0-9_]+|OPENAI_API_KEY|OPENAI_ADMIN_KEY|GEMINI_API_KEY|GOOGLE_API_KEY|GOOGLE_GENAI_[A-Z0-9_]+"
    r"|XAI_API_KEY|ANTHROPIC_API_KEY)\b"
)
KEY_VALUE = re.compile(
    r"\b(sk-(proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35})"
)


def _key_scope(root: Path) -> Iterator[Path]:
    yield from _files(root, ".github/workflows")
    for name in sorted(p.name for p in root.glob("compose*.y*ml")):
        yield root / name
    yield from _files(root, "ops/infra")


def check_eval_keys(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in _key_scope(root):
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            for match in (KEY_NAME.search(line), KEY_VALUE.search(line)):
                if match:
                    shown = match.group(0) if match.re is KEY_NAME else match.group(0)[:6] + "…"
                    found.append(
                        Violation(rel, number, "eval-keys", f"{shown}: no judge or labeler key here (§10.15; I-8)")
                    )
    return found
