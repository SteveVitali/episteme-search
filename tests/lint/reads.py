"""Lint rows of M1.4: the read lints (rows of the one harness, ``tests/lint/harness.py``).

M1.4 builds them so that it and M1.5, M1.6a and M1.6b are written under them (Part 11 §11.2); M1.7a keeps the ids and
the rest of their acceptance.

The request side is all product code but the writer side that §3.5.4's last row names ("Ingest, embedding, dedup,
retention, gate": ``ARTICLE_WRITERS``, each with its reason). A new package under ``es/`` is on the request side until
it is added there.

- ``read-relations`` (REQ-C1-08; Part 03 §3.5.4): on the request side, article rows come only from ``search_docs``,
  ``search_text``, ``listable_documents`` and ``llm_eligible_documents``: no statement reads ``documents`` or
  ``document_texts`` (after ``FROM``, ``JOIN`` or a comma of a ``FROM`` list). The one named exception is the rerank
  input builder (``es/search/rerank.py``, M1.6a), whose statement joins ``document_texts`` to ``listable_documents``
  (Part 05 §5.1.3). The prompt modules (``es/llm/``) read article rows only from ``llm_eligible_documents``.
- ``window-reader`` (REQ-F2-16; §3.5.3): ``search_window()`` is the only reader of ``window_days``. No product code or
  SQL names the key outside the audited command path (``es/ops/policy.py``), the seed (``es/config/policy.py``) and
  0001 itself; ``search_window()`` is called as a scalar subquery, ``(SELECT search_window())``.
- ``bounded-search`` (REQ-F2-16, REQ-C1-08; §3.5.3, §3.5.4): on the request side, every statement that reads
  ``search_docs`` or ``search_text`` (a ``SELECT``, a ``WITH``, an ``INSERT … SELECT``) carries, in each branch of a
  ``UNION``/``INTERSECT``/``EXCEPT`` that reads one, a ``listable`` that is not negated and a lower bound on
  ``published_at`` other than ``'-infinity'``, or reads through one of the two views. The two unbounded queries the
  spec allows (the ``lexeme_df`` rebuild, the late-vector backlog) serve no request and live on the writer side.
- ``mirror-writer`` (REQ-F2-03, REQ-C2-11; Part 05 §5.1.2): ``sync_search_rows`` is the only writer of the mirrored
  columns of the two search tables. No statement outside 0001 updates one of them (a subquery in the ``SET`` list
  included), inserts without a column list or with ``listable``, or writes them in an ``ON CONFLICT`` update; a
  statement whose table is named at run time (``Identifier`` over either table, ``UPDATE {}`` in an f-string) that
  assigns a mirrored column is refused, because its table cannot be read.
- ``lexical-rank`` (REQ-C2-03; §5.2.3): no SQL in product code uses ``ts_rank_cd`` or ranks on ``tsv`` (with or
  without a weights array); ranking reads ``tsv_head``.
- ``window-expiry`` (REQ-F3-03, REQ-C1-13; §3.5.3 "No expiry is stored on any row"; M1.7a): no migration writes a
  literal interval longer than a day, in any spelling Postgres reads: ``interval '90 days'``, ``interval '90' day``,
  ``'60 days'::interval``, ``CAST('90 days' AS interval)``, ISO ``'P3M'``, ``'2160 hours'``, ``'36:00:00'``,
  ``make_interval(days => 90)``, ``make_interval(hours => 24 * 90)`` or positional ``make_interval(0, 0, 0, 90)``.
  The window is ``window_days``, read through ``search_window()`` (``make_interval(hours => 24 * value::integer)``,
  not a literal), and nothing else fixes an expiry. A bound of a day or less (Q-65's 24-hour idempotency CHECK) is
  not a window.

- ``summary-validity`` (REQ-A3-30; Part 06 §6.8 "Validity"; M2.1): one statement decides which ``summaries`` row is
  valid, ``es/db/summaries.py``'s. No other product code reads ``summaries`` (after ``FROM``, ``JOIN`` or a comma of
  a ``FROM`` list); a ``DELETE FROM summaries`` (suppression, the ingest re-resolution) is a write, not a read. The
  generator's lease writer (M3.3) joins ``SUMMARY_READERS`` with its reason.

Scanned text: the string literals of Python files (docstrings left out, an f-string read whole with ``{}`` for its
fields, so a statement built around a constant fragment keeps its table and its clauses together), and SQL files with
their comments blanked. A fragment that begins with ``AND`` or ``OR`` is a predicate appended to a statement that
carries the bound, not a statement. A statement is read one literal at a time: keep each in one literal (or one
f-string), never ``HEAD + " WHERE …"``.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from tests.lint.harness import Violation, _parse, _rel, _walk

__all__ = [
    "ARTICLE_WRITERS",
    "MIRRORED_COLUMNS",
    "PROMPT_MODULES",
    "RERANK_BUILDER",
    "SUMMARY_READERS",
    "check_bounded_search",
    "check_lexical_rank",
    "check_mirror_writer",
    "check_read_relations",
    "check_summary_validity",
    "check_window_expiry",
    "check_window_reader",
    "sql_texts",
]

# §3.5.4's last row ("Ingest, embedding, dedup, retention, gate" read documents and its side tables directly): the
# writer side. Everything else in product code is the request side, which the read rows hold.
ARTICLE_WRITERS = {
    "es/ingest/": "P1 to P6 and the embed stage (the late-vector backlog)",
    "es/registry/": "the registry load and outlet flags re-resolve rights",
    "es/db/dedup.py": "the dedup ladder",
    "es/db/suppressions.py": "suppressions: the write function, scope resolution, the lift and put-back (M1.7b)",
    "es/db/migrations/": "the schema",
    "es/worker/": "maintenance jobs: retention, purge_removed, suppression_check, the lexeme_df rebuild",
    "es/ops/": "the gate and the operator's commands",
    "es/shell/purge.py": "purge",
    "eval/es_eval/writerside.py": "the evaluation's rebuilds of writer-side values: tsv_head at other head "
    "lengths, the embed stage's input tokens, the full lexeme frequencies (M1.9, ADR-036); eval-replay's teaser-only "
    "check (M1.10, ADR-039)",
}
PROMPT_MODULES = ("es/llm/",)  # §3.5.4: prompt builder, summary input and validity read llm_eligible_documents
RERANK_BUILDER = "es/search/rerank.py"  # §3.5.4's one named exception: document_texts joined to listable_documents
# Product code and its SQL (tests set up their own rows and are not scanned).
_PRODUCT = ("es/", "eval/", "ops/", "docker/")
INIT_MIGRATION = "es/db/migrations/0001_init.sql"  # byte for byte 0001 (I-7): sync_search_rows, search_window
WINDOW_DAYS_NAMERS = {
    "es/ops/policy.py": "the audited command path (the key registry)",
    "es/config/policy.py": "the seed",
    INIT_MIGRATION: "search_window() and the CHECK",
}
# The modules that read the summary cache (REQ-A3-30): the one validity read.
SUMMARY_READERS = {"es/db/summaries.py": "the one validity read of Part 06 §6.8 (M2.1)"}
# 0001's sync_search_rows mirrors these columns of documents (Part 03 §3.5.4 "One writer of the mirror").
MIRRORED_COLUMNS = frozenset(
    {"outlet_id", "published_at", "syndication_group_id", "is_group_canonical", "ai_input", "teaser_only", "listable"}
)
_SEARCH_TABLES = r"(?:\"?public\"?\.)?\"?(search_docs|search_text)\b\"?"


# --------------------------------------------------------------------------------------------------------------
# Text extraction


def _docstrings(tree: ast.Module) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _python_texts(tree: ast.Module) -> Iterator[tuple[int, str]]:
    skip = _docstrings(tree)
    inside_fstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts: list[str] = []
            for value in node.values:
                inside_fstrings.add(id(value))
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    parts.append(value.value)
                else:
                    parts.append("{}")
            yield node.lineno, "".join(parts)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in skip
            and id(node) not in inside_fstrings
        ):
            yield node.lineno, node.value


def _blank_sql_comments(text: str) -> str:
    """``--`` comments replaced by spaces (line count kept); quoted strings are left alone."""
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        quoted, cut = False, None
        for i, ch in enumerate(line):
            if ch == "'":
                quoted = not quoted
            elif not quoted and line.startswith("--", i):
                cut = i
                break
        out.append(
            line if cut is None else line[:cut] + " " * (len(line.rstrip("\n")) - cut) + line[len(line.rstrip("\n")) :]
        )
    return "".join(out)


def sql_texts(root: Path, path: Path) -> Iterator[tuple[int, str]]:
    """``(first line, text)`` for every scanned text of ``path``; a parse failure yields nothing (the harness's own
    ``parse`` violation reports it once, from the import rules)."""
    if path.suffix == ".sql":
        yield 1, _blank_sql_comments(path.read_text(encoding="utf-8", errors="replace"))
    elif path.suffix == ".py":
        tree, _error = _parse(root, path)
        if tree is not None:
            yield from _python_texts(tree)


def _files(root: Path, prefixes: tuple[str, ...]) -> Iterator[tuple[Path, str]]:
    for path in _walk(root):
        rel = _rel(root, path)
        if rel.startswith(prefixes) and path.suffix in {".py", ".sql"}:
            yield path, rel


def _line(first: int, text: str, at: int) -> int:
    return first + text.count("\n", 0, at)


def _statements(text: str) -> Iterator[tuple[int, str]]:
    """``(offset, statement)`` for each ``;``-separated statement of ``text``."""
    offset = 0
    for part in text.split(";"):
        yield offset, part
        offset += len(part) + 1


def _request_side(root: Path) -> Iterator[tuple[Path, str]]:
    for path, rel in _files(root, _PRODUCT):
        if not rel.startswith(tuple(ARTICLE_WRITERS)):
            yield path, rel


_JOIN = re.compile(r"\bjoin\s+(?:lateral\s+)?(?:only\s+)?(?:\"?public\"?\.)?\"?([A-Za-z_]\w*)", re.I)
_FROM = re.compile(r"\bfrom\b", re.I)
_FROM_END = re.compile(
    r"\b(where|join|inner|left|right|full|cross|natural|on|using|group|order|limit|offset|union|intersect|except|"
    r"having|window|returning|for|tablesample)\b",
    re.I,
)
_RELATION = re.compile(r"^\s*(?:only\s+)?(?:\"?public\"?\.)?\"?([A-Za-z_]\w*)\"?(?!\s*\()", re.I)


def _from_items(text: str, start: int) -> Iterator[tuple[int, str]]:
    """The relations of the ``FROM`` list that begins at ``start``: split at top-level commas, ended by a clause
    keyword, a closing parenthesis or ``;`` at depth 0. A function call (``unnest(…)``) or a subquery is no relation."""
    depth, item_start, i = 0, start, start
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (ch in ",;"):
            yield from _relation_at(text, item_start, i)
            if ch == ";":
                return
            item_start = i + 1
        elif depth == 0 and _FROM_END.match(text, i) and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            break
        i += 1
    yield from _relation_at(text, item_start, i)


def _relation_at(text: str, start: int, end: int) -> Iterator[tuple[int, str]]:
    match = _RELATION.match(text[start:end])
    if match:
        yield start + match.start(1), match[1].lower()


def relations(text: str) -> Iterator[tuple[int, str]]:
    """``(offset, name)`` of every relation a statement reads: after ``JOIN``, and each item of a ``FROM`` list."""
    for match in _JOIN.finditer(text):
        yield match.start(1), match[1].lower()
    for match in _FROM.finditer(text):
        yield from _from_items(text, match.end())


# --------------------------------------------------------------------------------------------------------------
# read-relations (REQ-C1-08)

_ARTICLE_TABLES = {"documents", "document_texts"}
_PROMPT_REFUSED = {"search_docs", "search_text", "listable_documents"}


def check_read_relations(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path, rel in _request_side(root):
        for first, text in sql_texts(root, path):
            if not _sqlish(text, path.suffix):
                continue  # prose (an error message) is not a read
            for at, name in relations(text):
                if name in _ARTICLE_TABLES:
                    if (
                        rel == RERANK_BUILDER
                        and name == "document_texts"
                        and re.search(r"\blistable_documents\b", text)
                    ):
                        continue
                    why = (
                        "request-side code takes article rows only from search_docs, search_text, listable_documents "
                        "and llm_eligible_documents (REQ-C1-08)"
                    )
                elif name in _PROMPT_REFUSED and rel.startswith(PROMPT_MODULES):
                    why = "the prompt modules read article rows only from llm_eligible_documents (§3.5.4, REQ-C1-08)"
                else:
                    continue
                found.append(Violation(rel, _line(first, text, at), "read-relations", f"reads {name}: {why}"))
    return found


# --------------------------------------------------------------------------------------------------------------
# window-reader (REQ-F2-16)

_BARE_WINDOW = re.compile(r"search_window\s*\(\s*\)")
_SCALAR_WINDOW = re.compile(r"\(\s*select\s+search_window\s*\(\s*\)\s*\)", re.I)
_SQL_START = re.compile(r"^\s*(select|with|insert|update|delete|create|alter|merge|copy)\b", re.I)
_FILTER = re.compile(r"\b(where|on|having)\b", re.I)


def _is_sql(text: str, suffix: str) -> bool:
    return suffix == ".sql" or bool(_SQL_START.match(text))


# A statement, or a fragment of one (a predicate, a FROM or JOIN tail) appended to a constant statement.
_SQL_PIECE = re.compile(r"^\s*(and|or|from|join|left|inner|cross|where|union)\b", re.I)


def _sqlish(text: str, suffix: str) -> bool:
    return _is_sql(text, suffix) or bool(_SQL_PIECE.match(text))


def check_window_reader(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path, rel in _files(root, _PRODUCT):
        if rel == INIT_MIGRATION:
            continue
        for first, text in sql_texts(root, path):
            sql = _is_sql(text, path.suffix)
            # The key named in SQL, or passed alone as a value (a bind parameter); prose (an error message) is not a
            # read.
            if rel not in WINDOW_DAYS_NAMERS and (text.strip() == "window_days" or sql):
                for match in re.finditer(r"\bwindow_days\b", text):
                    found.append(
                        Violation(
                            rel,
                            _line(first, text, match.start()),
                            "window-reader",
                            "names window_days: search_window() is its only reader (REQ-F2-16)",
                        )
                    )
            if not sql:
                continue
            for offset, statement in _statements(text):
                scalar = {
                    m.start() + m.group(0).lower().index("search_window") for m in _SCALAR_WINDOW.finditer(statement)
                }
                for match in _BARE_WINDOW.finditer(statement):
                    # A bare call in a select list runs once; in a filter it runs once a row (§3.5.3).
                    if match.start() not in scalar and _FILTER.search(statement, 0, match.start()):
                        found.append(
                            Violation(
                                rel,
                                _line(first, text, offset + match.start()),
                                "window-reader",
                                "calls search_window() bare in a filter: call it as (SELECT search_window()) (§3.5.3)",
                            )
                        )
    return found


# --------------------------------------------------------------------------------------------------------------
# bounded-search (REQ-F2-16, REQ-C1-08)

_SEARCH_TABLE_NAMES = {"search_docs", "search_text"}
_FRAGMENT = re.compile(r"^\s*(and|or)\b", re.I)
_SET_OPERATION = re.compile(r"\b(?:union(?:\s+all)?|intersect|except)\b", re.I)
_LISTABLE = re.compile(r"\b(?:\w+\.)?listable\b(?!_documents)", re.I)
_NEGATED_BEFORE = re.compile(r"\bnot\s*\(?\s*$", re.I)
_NEGATED_AFTER = re.compile(
    r"^\s*(?:(?:=|is)\s*(?:false|not\s+true)|(?:<>|!=)\s*true|is\s+distinct\s+from\s+true)", re.I
)
_LOWER_BOUND = re.compile(r"\bpublished_at\s*>=?(?!=)(?!\s*'-infinity')", re.I)
_VIEW = re.compile(r"\b(listable_documents|llm_eligible_documents)\b", re.I)


def _listed(branch: str) -> bool:
    """A ``listable`` in the branch that is not negated (``NOT listable``, ``listable = false``, …)."""
    return any(
        not _NEGATED_BEFORE.search(branch, 0, m.start()) and not _NEGATED_AFTER.match(branch[m.end() :])
        for m in _LISTABLE.finditer(branch)
    )


def _branches(statement: str) -> Iterator[tuple[int, str]]:
    offset = 0
    for match in _SET_OPERATION.finditer(statement):
        yield offset, statement[offset : match.start()]
        offset = match.end()
    yield offset, statement[offset:]


def check_bounded_search(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path, rel in _request_side(root):
        for first, text in sql_texts(root, path):
            if not _sqlish(text, path.suffix):
                continue
            for offset, statement in _statements(text):
                if _FRAGMENT.match(statement):
                    continue  # a predicate appended to a statement that carries the bound
                for start, branch in _branches(statement):
                    read = next(((at, n) for at, n in relations(branch) if n in _SEARCH_TABLE_NAMES), None)
                    if read is None or _VIEW.search(branch):
                        continue
                    if _listed(branch) and _LOWER_BOUND.search(branch):
                        continue
                    found.append(
                        Violation(
                            rel,
                            _line(first, text, offset + start + read[0]),
                            "bounded-search",
                            f"reads {read[1]} without listable and a published_at lower bound (REQ-F2-16, REQ-C1-08)",
                        )
                    )
    return found


# --------------------------------------------------------------------------------------------------------------
# mirror-writer (REQ-F2-03, REQ-C2-11)

_UPDATE = re.compile(rf"\bupdate\s+(?:only\s+)?{_SEARCH_TABLES}(?:\s+(?:as\s+)?\w+)?\s+set\b", re.I)
_UPDATE_RUNTIME = re.compile(r"\bupdate\s+(?:only\s+)?\{\}(?:\s+(?:as\s+)?\w+)?\s+set\b", re.I)
_INSERT = re.compile(rf"\binsert\s+into\s+{_SEARCH_TABLES}(?:\s+as\s+\w+)?\s*", re.I)
_CONFLICT_SET = re.compile(r"\bon\s+conflict\b[^;]*?\bdo\s+update\s+set\b", re.I)
_OTHER_WRITE = re.compile(rf"\b(?:copy|merge\s+into)\s+{_SEARCH_TABLES}", re.I)
_IDENTIFIER = re.compile(r"Identifier\(\s*(['\"]public['\"]\s*,\s*)?['\"](search_docs|search_text)['\"]")
_SET_END = re.compile(r"\b(from|where|returning)\b", re.I)


def _assigned(set_clause: str) -> set[str]:
    """The column names an UPDATE's SET list assigns (``a = …``, ``(a, b) = …``), split at top-level commas."""
    names: set[str] = set()
    depth, start, parts = 0, 0, []
    for i, ch in enumerate(set_clause):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(set_clause[start:i])
            start = i + 1
    parts.append(set_clause[start:])
    for part in parts:
        target = part.split("=", 1)[0]
        names.update(w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", target))
    return names


def _set_clause(text: str, start: int) -> str:
    """The SET list from ``start``: ended by ``FROM``, ``WHERE``, ``RETURNING`` or ``;`` at depth 0, so a subquery's
    ``FROM`` inside an assigned value does not end it."""
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and (
            ch == ";" or (_SET_END.match(text, i) and not (text[i - 1].isalnum() or text[i - 1] == "_"))
        ):
            return text[start:i]
    return text[start:]


def _column_list(text: str, start: int) -> str | None:
    """The parenthesized column list at ``start``, or None when the insert has none."""
    if not text.startswith("(", start):
        return None
    end = text.find(")", start)
    return text[start + 1 : end if end >= 0 else len(text)]


def _mirror_violations(text: str) -> Iterator[tuple[int, str]]:
    for match in _UPDATE.finditer(text):
        written = _assigned(_set_clause(text, match.end())) & MIRRORED_COLUMNS
        if written:
            yield match.start(), f"updates {match[1]}.{', '.join(sorted(written))}"
    for match in _UPDATE_RUNTIME.finditer(text):
        written = _assigned(_set_clause(text, match.end())) & MIRRORED_COLUMNS
        if written:
            yield match.start(), f"updates a table named at run time, assigning {', '.join(sorted(written))}"
    for match in _INSERT.finditer(text):
        columns = _column_list(text, match.end())
        if columns is None:
            yield match.start(), f"inserts {match[1]} without a column list (listable written by position)"
        elif re.search(r"\blistable\b", columns, re.I):
            yield match.start(), f"inserts {match[1]} with listable (a new row is unlisted until sync_search_rows)"
        statement_end = text.find(";", match.end())
        rest = text[match.end() : statement_end if statement_end >= 0 else len(text)]
        conflict = _CONFLICT_SET.search(rest)
        if conflict:
            written = _assigned(_set_clause(rest, conflict.end())) & MIRRORED_COLUMNS
            if written:
                yield match.start(), f"ON CONFLICT updates {match[1]}.{', '.join(sorted(written))}"
    for match in _OTHER_WRITE.finditer(text):
        yield match.start(), f"bulk-writes {match[1]}"


def check_mirror_writer(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path, rel in _files(root, _PRODUCT):
        if rel == INIT_MIGRATION:
            continue
        if path.suffix == ".py":  # the source text: Identifier's argument is a literal of its own
            source = path.read_text(encoding="utf-8", errors="replace")
            for match in _IDENTIFIER.finditer(source):
                found.append(
                    Violation(
                        rel,
                        _line(1, source, match.start()),
                        "mirror-writer",
                        f"composes a statement over {match[2]} (its columns cannot be checked) (REQ-F2-03)",
                    )
                )
        for first, text in sql_texts(root, path):
            for at, what in _mirror_violations(text):
                found.append(
                    Violation(
                        rel,
                        _line(first, text, at),
                        "mirror-writer",
                        f"{what}: sync_search_rows is the only writer of the mirrored columns (REQ-F2-03)",
                    )
                )
    return found


# --------------------------------------------------------------------------------------------------------------
# lexical-rank (REQ-C2-03)

_RANK_CD = re.compile(r"\bts_rank_cd\s*\(", re.I)
# ts_rank([weights,] vector, query, …): a weights array ('{…}', ARRAY[…], a parameter) may come first.
_RANK_ON_TSV = re.compile(
    r"\bts_rank\s*\(\s*(?:(?:'[^']*'|array\s*\[[^\]]*\]|[^,()']+)(?:::[\w\[\]]+)?\s*,\s*)?(?:\w+\.)?tsv\s*,", re.I
)


def check_lexical_rank(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path, rel in _files(root, _PRODUCT):
        for first, text in sql_texts(root, path):
            for pattern, what in ((_RANK_CD, "uses ts_rank_cd"), (_RANK_ON_TSV, "ranks on tsv")):
                for match in pattern.finditer(text):
                    found.append(
                        Violation(
                            rel,
                            _line(first, text, match.start()),
                            "lexical-rank",
                            f"{what}: the lexical leg ranks with ts_rank(tsv_head, q, 1) (REQ-C2-03)",
                        )
                    )
    return found


# --------------------------------------------------------------------------------------------------------------
# window-expiry (REQ-F3-03)

_MIGRATIONS = "es/db/migrations/"
_DAY_HOURS = 24
# A quoted interval: interval '…' (with an optional trailing field, interval '90' day), '…'::interval, CAST('…' AS
# interval).
_INTERVAL_TEXT = re.compile(
    r"\binterval\s*'([^']*)'(\s*(?:years?|months?|weeks?|days?|hours?)\b)?"
    r"|'([^']*)'\s*::\s*interval\b"
    r"|\bcast\s*\(\s*'([^']*)'\s*as\s+interval\b",
    re.I,
)
_DAY_UNIT = re.compile(r"\d\s*(?:years?|y|mons?|months?|weeks?|w|days?|d)\b", re.I)
_ISO_DAYS = re.compile(r"^\s*P\d+(?:\.\d+)?[YMWD]", re.I)
_ISO_HOURS = re.compile(r"^\s*P[^T']*T(\d+(?:\.\d+)?)H", re.I)
_HOURS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:hours?|h)\b", re.I)
_CLOCK = re.compile(r"(?:^|\s)(\d+):\d{2}(?::\d{2})?")
_MAKE_INTERVAL = re.compile(r"\bmake_interval\s*\(((?:[^()]|\([^()]*\))*)\)", re.I)
_MAKE_FIELDS = ("years", "months", "weeks", "days", "hours", "mins", "secs")
_FIELD_HOURS = {"years": 24 * 365, "months": 24 * 28, "weeks": 24 * 7, "days": 24, "hours": 1, "mins": 1 / 60,
                "secs": 1 / 3600}  # fmt: skip


def _literal_hours(text: str) -> float:
    """The length of an interval's text, in hours, as far as it can be over a day (a calendar field counts as more)."""
    if _DAY_UNIT.search(text) or _ISO_DAYS.match(text):
        return float("inf")
    hours = sum(float(h) for h in _HOURS.findall(text))
    hours += sum(float(h) for h in _ISO_HOURS.findall(text))
    hours += sum(float(h) for h in _CLOCK.findall(text))
    return hours


def _constant(expr: str) -> float | None:
    """The value of a numeric literal expression (``24 * 90``), or None when it reads anything else."""
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError:
        return None
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.operator, ast.unaryop)
    if not all(isinstance(node, allowed) for node in ast.walk(tree)):
        return None
    if not all(isinstance(n.value, int | float) for n in ast.walk(tree) if isinstance(n, ast.Constant)):
        return None
    try:
        value = eval(compile(tree, "<interval>", "eval"), {"__builtins__": {}})  # noqa: S307 -- numeric literals only
    except ArithmeticError:
        return None
    return float(value)


def _make_interval_hours(args: str) -> float:
    """The literal part of a ``make_interval`` call, in hours (named or positional arguments)."""
    hours = 0.0
    for position, arg in enumerate(a for a in args.split(",") if a.strip()):
        name, sep, expr = arg.partition("=>")
        field = name.strip().lower() if sep else (_MAKE_FIELDS[position] if position < len(_MAKE_FIELDS) else "")
        value = _constant(expr if sep else arg)
        if field in _FIELD_HOURS and value:
            hours += abs(value) * _FIELD_HOURS[field]
    return hours


def _expiry_literals(text: str) -> Iterator[int]:
    """Offsets of the literal intervals longer than a day in one statement."""
    for match in _INTERVAL_TEXT.finditer(text):
        literal = (match.group(1) or "") + (match.group(2) or "") or match.group(3) or match.group(4) or ""
        if _literal_hours(literal) > _DAY_HOURS:
            yield match.start()
    for match in _MAKE_INTERVAL.finditer(text):
        if _make_interval_hours(match.group(1)) > _DAY_HOURS:
            yield match.start()


def check_window_expiry(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path, rel in _files(root, (_MIGRATIONS,)):
        if path.suffix != ".sql":
            continue
        for first, text in sql_texts(root, path):
            for offset in _expiry_literals(text):
                found.append(
                    Violation(
                        rel,
                        _line(first, text, offset),
                        "window-expiry",
                        "a literal interval over a day: the window is window_days through search_window() (REQ-F3-03)",
                    )
                )
    return found


# --------------------------------------------------------------------------------------------------------------
# summary-validity (REQ-A3-30)

_DELETE_SUMMARIES = re.compile(r"^\s*delete\s+from\s+(?:only\s+)?(?:\"?public\"?\.)?\"?summaries\b", re.I)


def check_summary_validity(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path, rel in _files(root, _PRODUCT):
        if rel in SUMMARY_READERS or rel.startswith(_MIGRATIONS):
            continue
        for first, text in sql_texts(root, path):
            if not _sqlish(text, path.suffix):
                continue
            for offset, statement in _statements(text):
                deleted = _DELETE_SUMMARIES.match(statement)
                for at, name in relations(statement):
                    if name != "summaries" or (deleted and at < deleted.end()):
                        continue
                    found.append(
                        Violation(
                            rel,
                            _line(first, text, offset + at),
                            "summary-validity",
                            "reads summaries: es/db/summaries.py holds the one validity read (REQ-A3-30)",
                        )
                    )
    return found
