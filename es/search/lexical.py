"""The lexical leg (spec Part 05 §5.2; REQ-C2-03 to REQ-C2-05, REQ-A3-04).

``LexicalRetriever`` is the seam (§5.1.1; the graduation spike of §5.12.3 swaps its implementation);
``SqlLexicalRetriever`` is the launch implementation:

1. **Parse** (§5.2.2). ``websearch_to_tsquery('english', q)::text`` runs once; ``parse_tsquery`` reads that canonical
   text into ``branches``, ``free``, ``hard`` and ``usable``. An empty or unusable query runs no match query and gives
   an empty list (a normal result, not a degradation).
2. **Level 1** (§5.2.3): AND of the parsed query on ``tsv`` (GIN), ranked by ``ts_rank(tsv_head, tq, 1)`` over at most
   the 5,000 newest eligible matches, ties by ``published_at`` descending then ``document_id``, at most 200 rows.
3. **Level 2** (§5.2.4): when level 1 returned fewer than ``relax_min_hits`` rows and ``free`` holds at least 3
   lexemes, one relaxation over the ≤ 8 rarest (``lexeme_df``; a missing lexeme counts 0) keeping phrases and
   negations hard, excluding level 1's ids, appended after them and cut at 200.

Every hard filter of §5.4 that applies here (``listable``, the window and date bounds, ``sources``,
``exclude_sources``, Ask's re-run predicate) is a predicate of the inner match query, before its ``LIMIT``; only the
predicates in use are sent (§5.2.3). The caller owns the transaction: the retriever runs inside the request's snapshot
(§5.1.3 step 4) and reads ``$lo`` from it, never ``window_days`` (REQ-F2-16).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from es.config.search import LexicalSettings, load_search_settings
from es.obs.metrics import METRICS

__all__ = [
    "LIST_LENGTH",
    "RANK_CAP",
    "RANK_CAP_METRIC",
    "RELAXATION_METRIC",
    "RELAXED_ROWS_METRIC",
    "RELAX_MAX_LEXEMES",
    "RELAX_MIN_LEXEMES",
    "LexicalFilters",
    "LexicalHit",
    "LexicalLevel",
    "LexicalResult",
    "LexicalRetriever",
    "ParsedQuery",
    "QueryParseError",
    "SqlLexicalRetriever",
    "at_least",
    "level_sql",
    "parse_tsquery",
    "rarest",
    "relaxed_tsquery",
]

# The code constants of §5.1.4.
TEXT_SEARCH_CONFIG = "english"  # §5.1.4; _PARSE and the publishing code (es.ingest.texts) both name it
LIST_LENGTH = 200  # rows a leg returns
RANK_CAP = 5_000  # the newest eligible matches a level ranks; row 5,001 only detects the cap
RELAX_MAX_LEXEMES = 8
RELAX_MIN_LEXEMES = 3

RANK_CAP_METRIC = "search_lexical_rank_cap_reached"
RELAXATION_METRIC = "search_lexical_relaxations"
RELAXED_ROWS_METRIC = "search_lexical_relaxed_rows"
METRICS.declare(RANK_CAP_METRIC, "lexical levels whose matches reached the 5,000-row rank cap (Part 05 §5.2.3)")
METRICS.declare(RELAXATION_METRIC, "lexical searches that ran the relaxed level 2 (Part 05 §5.2.4)")
METRICS.declare(RELAXED_ROWS_METRIC, "rows the relaxed level 2 added after level 1's (Part 05 §5.2.4)")

type AsyncConn = psycopg.AsyncConnection[Any]


# --------------------------------------------------------------------------------------------------------------
# §5.2.2: the canonical tsquery text, read into its parts


class QueryParseError(ValueError):
    """Text that is not the canonical tsquery text ``websearch_to_tsquery(...)::text`` prints."""


@dataclass(frozen=True, slots=True)
class Lexeme:
    text: str


@dataclass(frozen=True, slots=True)
class Not:
    child: Node


@dataclass(frozen=True, slots=True)
class Phrase:
    """``left <N> right`` (``<->`` is ``<1>``)."""

    left: Node
    distance: int
    right: Node


@dataclass(frozen=True, slots=True)
class And:
    items: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Or:
    items: tuple[Node, ...]


type Node = Lexeme | Not | Phrase | And | Or

_TOKEN = re.compile(r"\s*(?:(?P<lex>'(?:[^'\\]|''|\\.)*')(?P<suffix>:[*A-Da-d]+)?|(?P<op><->|<\d+>|[!&|()]))")


def _tokens(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    position = 0
    while position < len(text):
        if text[position:].strip() == "":
            break
        match = _TOKEN.match(text, position)
        if match is None:
            raise QueryParseError(f"unexpected text at {position}: {text[position : position + 20]!r}")
        if match["lex"] is not None:
            if match["suffix"]:  # websearch_to_tsquery never writes weights or prefixes
                raise QueryParseError(f"a lexeme with a suffix {match['suffix']!r}")
            body = match["lex"][1:-1]
            out.append(("lex", re.sub(r"''|\\(.)", lambda m: m.group(1) or "'", body)))
        else:
            out.append(("op", match["op"]))
        position = match.end()
    return out


class _Parser:
    """Recursive descent with tsquery's precedence: ``!`` binds tightest, then ``<->``, ``&``, ``|``."""

    def __init__(self, text: str) -> None:
        self.tokens = _tokens(text)
        self.at = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self, op: str) -> bool:
        if self.peek() == ("op", op):
            self.at += 1
            return True
        return False

    def parse(self) -> Node | None:
        if not self.tokens:
            return None
        node = self.or_expr()
        if self.peek() is not None:
            raise QueryParseError(f"unexpected token {self.peek()!r}")
        return node

    def or_expr(self) -> Node:
        items = [self.and_expr()]
        while self.take("|"):
            items.append(self.and_expr())
        return items[0] if len(items) == 1 else Or(tuple(_flatten(items, Or)))

    def and_expr(self) -> Node:
        items = [self.phrase_expr()]
        while self.take("&"):
            items.append(self.phrase_expr())
        return items[0] if len(items) == 1 else And(tuple(_flatten(items, And)))

    def phrase_expr(self) -> Node:
        node = self.unary()
        while (token := self.peek()) is not None and token[0] == "op" and token[1].startswith("<"):
            self.at += 1
            distance = 1 if token[1] == "<->" else int(token[1][1:-1])
            node = Phrase(node, distance, self.unary())
        return node

    def unary(self) -> Node:
        if self.take("!"):
            return Not(self.unary())
        token = self.peek()
        if token is None:
            raise QueryParseError("the query ends where an operand is expected")
        if token[0] == "lex":
            self.at += 1
            return Lexeme(token[1])
        if self.take("("):
            node = self.or_expr()
            if not self.take(")"):
                raise QueryParseError("an unclosed parenthesis")
            return node
        raise QueryParseError(f"unexpected token {token!r}")


def _flatten(items: list[Node], kind: type[And] | type[Or]) -> list[Node]:
    flat: list[Node] = []
    for item in items:
        flat.extend(item.items if isinstance(item, kind) else (item,))
    return flat


def quote(lexeme: str) -> str:
    """A lexeme as tsquery text: quoted, so it is taken as already normalized (§5.2.4 step 3)."""
    return "'" + lexeme.replace("\\", "\\\\").replace("'", "''") + "'"


def render(node: Node) -> str:
    """tsquery text for ``node``; every compound operand but a negation is parenthesized, so precedence never
    decides."""

    def operand(child: Node) -> str:  # a lexeme and a negation delimit themselves
        return render(child) if isinstance(child, Lexeme | Not) else f"( {render(child)} )"

    match node:
        case Lexeme(text):
            return quote(text)
        case Not(child):
            return f"!{operand(child)}"
        case Phrase(left, distance, right):
            op = "<->" if distance == 1 else f"<{distance}>"
            return f"{operand(left)} {op} {operand(right)}"
        case And(items):
            return " & ".join(operand(i) for i in items)
        case Or(items):
            return " | ".join(operand(i) for i in items)


def _positive(node: Node) -> bool:
    """Holds a lexeme that is not under a negation: what anchors a match on the GIN index."""
    match node:
        case Lexeme():
            return True
        case Not():
            return False
        case Phrase(left, _, right):
            return _positive(left) or _positive(right)
        case And(items):
            return any(_positive(i) for i in items)
        case Or(items):
            return all(_positive(i) for i in items)


def _conjuncts(node: Node) -> tuple[Node, ...]:
    return node.items if isinstance(node, And) else (node,)


@dataclass(frozen=True, slots=True)
class ParsedQuery:
    """§5.2.2's parts of the canonical text ``text``."""

    text: str
    branches: tuple[Node, ...]
    free: tuple[str, ...]  # distinct bare positive lexemes of a single-branch query, in query order
    hard: tuple[Node, ...]  # its phrases and negations
    usable: bool

    @property
    def empty(self) -> bool:
        return not self.branches


def parse_tsquery(text: str) -> ParsedQuery:
    """Read ``websearch_to_tsquery('english', q)::text`` (§5.2.2). ``usable`` is true when every branch holds at least
    one positive lexeme or phrase; an empty text (only stop words) has no branch and is not usable."""
    node = _Parser(text).parse()
    if node is None:
        return ParsedQuery(text, (), (), (), False)
    branches = node.items if isinstance(node, Or) else (node,)
    usable = all(any(_positive(c) for c in _conjuncts(b)) for b in branches)
    if len(branches) > 1:
        return ParsedQuery(text, branches, (), (), usable)
    free: list[str] = []
    hard: list[Node] = []
    for conjunct in _conjuncts(node):
        if isinstance(conjunct, Lexeme):
            if conjunct.text not in free:
                free.append(conjunct.text)
        else:
            hard.append(conjunct)
    return ParsedQuery(text, branches, tuple(free), tuple(hard), usable)


# --------------------------------------------------------------------------------------------------------------
# §5.2.4: the relaxed query


def rarest(free: Sequence[str], ndoc: dict[str, int]) -> list[str]:
    """``free`` by document frequency ascending (a lexeme ``lexeme_df`` lacks counts 0), then by lexeme text; the
    first ``RELAX_MAX_LEXEMES``."""
    return sorted(free, key=lambda w: (ndoc.get(w, 0), w))[:RELAX_MAX_LEXEMES]


def at_least(k: int, lexemes: Sequence[str]) -> str:
    """tsquery text true for exactly the documents holding at least ``k`` of ``lexemes`` (already quoted), built by
    halves: at least i of the first half and k - i of the second, OR'd over i (Q-118). It is the same query as the OR of
    every k-lexeme AND combination, with the same distinct lexemes and, for 1 < k < n, the same top operator ``|``, so
    matches and ``ts_rank`` are unchanged (PostgreSQL ranks over a query's distinct operands and its top operator), in
    48 operands at n' = 8 where the combinations take 280; a GIN scan's work grows with the operands (ADR-093)."""
    n = len(lexemes)
    if not 1 <= k <= n:
        raise ValueError(f"at least {k} of {n} lexemes")
    if k == 1:
        return " | ".join(lexemes)
    if k == n:
        return " & ".join(lexemes)
    first, second = lexemes[: n // 2], lexemes[n // 2 :]
    terms = []
    for i in range(max(0, k - len(second)), min(k, len(first)) + 1):
        parts = ([at_least(i, first)] if i else []) + ([at_least(k - i, second)] if k - i else [])
        terms.append(" & ".join(_group(p) for p in parts) if len(parts) > 1 else parts[0])
    return " | ".join(_group(t) for t in terms)


_ONE_LEXEME = re.compile(r"'(?:[^'\\]|''|\\.)*'")


def _group(text: str) -> str:
    """An operand of ``&`` or ``|`` in :func:`at_least`: parenthesized unless it is one quoted lexeme."""
    return text if _ONE_LEXEME.fullmatch(text) else f"( {text} )"


def relaxed_tsquery(parsed: ParsedQuery, ndoc: dict[str, int], settings: LexicalSettings) -> str | None:
    """``(at least k of the n' rarest free lexemes) & hard``, or None when §5.2.4 does not relax (fewer than 3 free
    lexemes, or a query with ``or``). The first part is :func:`at_least`: the OR of every k-lexeme AND combination of
    §5.2.4 step 3, written by halves (Q-118)."""
    if len(parsed.branches) != 1 or len(parsed.free) < RELAX_MIN_LEXEMES:
        return None
    kept = rarest(parsed.free, ndoc)
    k = settings.required(len(kept))
    relaxed = at_least(k, [quote(w) for w in kept])
    if not parsed.hard:
        return relaxed
    return " & ".join([f"( {relaxed} )", *(f"( {render(h)} )" for h in parsed.hard)])


# --------------------------------------------------------------------------------------------------------------
# §5.2.3 and §5.4: the level statement


@dataclass(frozen=True, slots=True)
class LexicalFilters:
    """The request's hard filters as the lexical leg applies them (§5.4).

    ``window_start`` is ``now() - search_window()`` read in the request's snapshot; the leg's lower bound ``lo`` is
    the later of it and ``published_after``, taken here so no caller can pass an earlier one (I-2).
    ``published_before`` None means no upper bound. ``sources`` None means no filter; an empty tuple (present but
    fully unresolved) matches nothing. ``ai_eligible`` is Ask's re-run predicate (§5.9)."""

    window_start: datetime
    published_after: datetime | None = None
    published_before: datetime | None = None
    sources: tuple[UUID, ...] | None = None
    exclude_sources: tuple[UUID, ...] = ()
    ai_eligible: bool = False

    @property
    def lo(self) -> datetime:
        if self.published_after is None:
            return self.window_start
        return max(self.window_start, self.published_after)

    @property
    def matches_nothing(self) -> bool:
        return self.sources == ()


# The predicates of the inner match query, each sent only when in use (§5.2.3 "Both legs are sent with only the
# predicates in use"). Fragments, not statements: each is appended to _LEVEL's WHERE, which carries the bound.
_HI = " AND published_at < %(hi)s"
_SOURCES = " AND outlet_id = ANY (%(src)s::uuid[])"
_EXCLUDE = " AND NOT (outlet_id = ANY (%(ex)s::uuid[]))"
_AI_ELIGIBLE = (
    " AND EXISTS (SELECT 1 FROM search_docs s WHERE s.document_id = search_text.document_id"
    " AND s.ai_input AND NOT s.teaser_only)"
)
_NOT_LEVEL1 = " AND document_id <> ALL (%(level1)s::uuid[])"

_PARSE = "SELECT websearch_to_tsquery('english', %s)::text"  # §5.2.2: once per request

# §5.2.3's statement. `matched` counts up to RANK_CAP + 1; reaching it is the cap.
_LEVEL = """
WITH m AS MATERIALIZED (
  SELECT document_id, published_at FROM search_text
  WHERE tsv @@ %(tq)s::tsquery AND listable AND published_at >= %(lo)s{predicates}
  ORDER BY published_at DESC, document_id LIMIT {detect}),
k AS (SELECT document_id FROM m ORDER BY published_at DESC, document_id LIMIT {cap})
SELECT t.document_id, t.syndication_group_id, t.is_group_canonical, t.published_at,
       ts_rank(t.tsv_head, %(tq)s::tsquery, 1) AS r, (SELECT count(*) FROM m) AS matched
FROM k JOIN search_text t USING (document_id)
ORDER BY r DESC, t.published_at DESC, t.document_id LIMIT {length}
"""


def level_sql(filters: LexicalFilters, *, exclude_level1: bool) -> str:
    """The level statement with exactly the predicates in use."""
    predicates = "".join(
        fragment
        for fragment, used in (
            (_HI, filters.published_before is not None),
            (_SOURCES, filters.sources is not None),
            (_EXCLUDE, bool(filters.exclude_sources)),
            (_AI_ELIGIBLE, filters.ai_eligible),
            (_NOT_LEVEL1, exclude_level1),
        )
        if used
    )
    return _LEVEL.format(predicates=predicates, detect=RANK_CAP + 1, cap=RANK_CAP, length=LIST_LENGTH)


def _params(filters: LexicalFilters, tq: str, level1: Sequence[UUID]) -> dict[str, Any]:
    return {
        "tq": tq,
        "lo": filters.lo,
        "hi": filters.published_before,
        "src": list(filters.sources or ()),
        "ex": list(filters.exclude_sources),
        "level1": list(level1),
    }


# --------------------------------------------------------------------------------------------------------------
# The seam and its launch implementation


@dataclass(frozen=True, slots=True)
class LexicalHit:
    document_id: UUID
    syndication_group_id: UUID | None
    is_group_canonical: bool
    published_at: datetime
    rank: float  # ts_rank(tsv_head, tq, 1)
    level: int  # 1 (AND) or 2 (relaxed)


@dataclass(frozen=True, slots=True)
class LexicalLevel:
    level: int
    matched: int  # eligible matches counted, at most RANK_CAP + 1 (0 when the level returned no row)
    rows: int  # rows the level added to the list

    @property
    def capped(self) -> bool:
        return self.matched > RANK_CAP


@dataclass(frozen=True, slots=True)
class LexicalResult:
    """The lexical list (≤ 200, level-1 rows first) with what Ask's hand-over and the metrics read (§5.9 step 3)."""

    parsed: ParsedQuery
    hits: tuple[LexicalHit, ...] = ()
    levels: tuple[LexicalLevel, ...] = field(default=())

    @property
    def relaxed(self) -> bool:
        return len(self.levels) > 1


class LexicalRetriever(Protocol):
    """The lexical leg's seam (§5.1.1). ``retrieve`` runs on the caller's connection, inside its snapshot."""

    async def retrieve(self, conn: AsyncConn, q: str, filters: LexicalFilters) -> LexicalResult: ...


class SqlLexicalRetriever:
    """The launch implementation: Postgres full-text search, AND then one relaxation (§5.2)."""

    def __init__(self, settings: LexicalSettings | None = None) -> None:
        # The reviewed settings of config/search.toml (§5.1.4), unless a test passes its own.
        self.settings = settings if settings is not None else load_search_settings().lexical

    async def parse(self, conn: AsyncConn, q: str) -> ParsedQuery:
        """§5.2.2: one ``websearch_to_tsquery`` per request, then the Python reading of its text."""
        row = await (await conn.execute(_PARSE, [q])).fetchone()
        return parse_tsquery(row[0] if row else "")

    async def retrieve(self, conn: AsyncConn, q: str, filters: LexicalFilters) -> LexicalResult:
        parsed = await self.parse(conn, q)
        if parsed.empty or not parsed.usable or filters.matches_nothing:
            return LexicalResult(parsed)  # no match query: nothing could be ranked
        hits, level1 = await self._level(conn, 1, parsed.text, filters, ())
        levels = [level1]
        if len(hits) < self.settings.relax_min_hits and len(parsed.free) >= RELAX_MIN_LEXEMES:
            relaxed = relaxed_tsquery(parsed, await _ndoc(conn, parsed.free), self.settings)
            if relaxed is not None:
                more, level2 = await self._level(conn, 2, relaxed, filters, [h.document_id for h in hits])
                added = more[: LIST_LENGTH - len(hits)]
                hits += added
                levels.append(LexicalLevel(2, level2.matched, len(added)))
                METRICS.add(RELAXATION_METRIC)
                METRICS.add(RELAXED_ROWS_METRIC, len(added))
        return LexicalResult(parsed, tuple(hits), tuple(levels))

    async def _level(
        self, conn: AsyncConn, level: int, tq: str, filters: LexicalFilters, level1: Sequence[UUID]
    ) -> tuple[list[LexicalHit], LexicalLevel]:
        statement = level_sql(filters, exclude_level1=level == 2)
        async with conn.cursor(row_factory=dict_row) as cur:
            rows = await (await cur.execute(statement, _params(filters, tq, level1))).fetchall()
        hits = [
            LexicalHit(
                r["document_id"], r["syndication_group_id"], r["is_group_canonical"], r["published_at"], r["r"], level
            )
            for r in rows
        ]
        matched = int(rows[0]["matched"]) if rows else 0
        if matched > RANK_CAP:
            METRICS.add(RANK_CAP_METRIC)
        return hits, LexicalLevel(level, matched, len(hits))


async def _ndoc(conn: AsyncConn, free: Sequence[str]) -> dict[str, int]:
    """``lexeme_df.ndoc`` of the free lexemes; a lexeme the table lacks (or an empty table) is absent here and counts
    0 (§5.2.5)."""
    cur = await conn.execute("SELECT word, ndoc FROM lexeme_df WHERE word = ANY (%s::text[])", [list(free)])
    rows = await cur.fetchall()
    return {str(word): int(ndoc) for word, ndoc in rows}
