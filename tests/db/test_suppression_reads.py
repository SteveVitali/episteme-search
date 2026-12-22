"""Suppressions on every read path present at M1 (spec Part 02 §2.8 "Enforcement points", Part 03 §3.6.3, Part 05
§5.7.1; REQ-B2-19, I-2; M1.7b AC-2).

At M1 the paths that return documents are EP-01's first page (the candidate queries, then hydration through
``listable_documents``) and its later pages (the frozen set, hydrated again through the view on every read). The
property test applies random suppressions through the one writer (``apply_suppression``, as ``es_api``): some before
the search, some between its first page and the rest. Every served document must then be outside every ``remove``
that was active when it was read, show ``ai_input: deny`` and no summary under an ``ai_off``, and show no blurb under a
``blurb_off`` (the display switch is on here, so a blurb would show). The coverage is computed here from the url_keys,
not by the code under test. The property runs over REST and over MCP's ``search_news`` (M4a.5: REQ-B2-19's MCP tools).

A suppressed document answers exactly like one that never existed: two clones hold the same corpus, one with an extra
document that is then removed; the same request against each gives the same response. HTTP 451 appears nowhere: not in
the problem registry, not in the OpenAPI document, not in the code. Synthetic text (I-6); the database clock is never
moved.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from es.api.app import create_app
from es.api.problems import PROBLEMS
from es.clock import FakeClock
from es.db.suppressions import Scope, Suppression, apply_suppression
from es.domain.rights import SuppressionBasis, SuppressionEffect
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet
from tests.db.test_search_pipeline import put
from tests.support.api import FIXTURE_KEY, NOW, TEST_HOST, client, fixture_keys
from tests.support.database import Database
from tests.support.mcp import call_tool
from tests.support.pipeline import record_opt_out, run
from tests.support.search import as_api, rows_of, scalar, search_services

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."
DOMAINS = ("north.example", "south.example", "east.example", "west.example")
SECTIONS = ("/city", "/city-hall", "/sport")
PER_OUTLET = 12
QUERY = "harbor ferry schedule"
REMOVE, AI_OFF, BLURB_OFF = SuppressionEffect.REMOVE, SuppressionEffect.AI_OFF, SuppressionEffect.BLURB_OFF


def _key(k: int, i: int) -> str:
    """Document ``i`` of outlet ``k``: every fourth on a subdomain, the rest across three sections (two share their
    first letters, so a prefix must stop at a ``/``)."""
    host = DOMAINS[k] if i % 4 else f"news.{DOMAINS[k]}"
    return f"{host}{SECTIONS[i % 3]}/story-{k}-{i}"


@dataclass(frozen=True)
class Supp:
    """One random suppression: ``kind`` with a target (a document index, an outlet index, a section index)."""

    kind: str  # document | url_key | host | subdomain | host_prefix
    target: int
    section: int
    effect: SuppressionEffect
    between: bool  # applied after the first page, before the rest

    def scope(self, ids: list[UUID], keys: list[str]) -> Scope:
        if self.kind == "document":
            return Scope.document(ids[self.target])
        if self.kind == "url_key":
            return Scope.url(keys[self.target])
        domain = DOMAINS[self.target % len(DOMAINS)]
        if self.kind == "host":
            return Scope.host(domain)
        if self.kind == "subdomain":
            return Scope.host(f"news.{domain}")
        return Scope.host_prefix(domain, SECTIONS[self.section])

    def covers(self, index: int, keys: list[str]) -> bool:
        """The rule of §2.8, restated from the url_keys: a host and its subdomains, a prefix at a ``/`` boundary."""
        if self.kind in ("document", "url_key"):
            return index == self.target
        host, _, rest = keys[index].partition("/")
        path, domain = "/" + rest, DOMAINS[self.target % len(DOMAINS)]
        if self.kind == "host":
            return host == domain or host.endswith("." + domain)
        if self.kind == "subdomain":
            return host == f"news.{domain}"
        prefix = SECTIONS[self.section]
        return host == domain and (path == prefix or path.startswith(prefix + "/"))


SUPPS = st.builds(
    Supp,
    kind=st.sampled_from(["document", "url_key", "host", "subdomain", "host_prefix"]),
    target=st.integers(0, len(DOMAINS) * PER_OUTLET - 1),
    section=st.integers(0, len(SECTIONS) - 1),
    effect=st.sampled_from([REMOVE, AI_OFF, BLURB_OFF]),
    between=st.booleans(),
)


@dataclass(frozen=True)
class Case:
    supps: list[Supp]
    mode: str
    sort: str
    first: int


CASES = st.builds(
    Case,
    supps=st.lists(SUPPS, max_size=4),
    mode=st.sampled_from(["hybrid", "lexical", "semantic"]),
    sort=st.sampled_from(["relevance", "newest"]),
    first=st.sampled_from([7, 10, 25]),
)
PLAIN = Case([], "hybrid", "relevance", 10)
MIXED = Case(
    [
        Supp("host_prefix", 0, 0, REMOVE, False),  # north.example/city, not /city-hall, not news.north.example
        Supp("subdomain", 1, 0, AI_OFF, False),
        Supp("host", 2, 0, REMOVE, True),  # east.example and news.east.example, between pages
        Supp("document", 13, 0, BLURB_OFF, True),
        Supp("url_key", 47, 0, REMOVE, True),
    ],
    "hybrid",
    "relevance",
    7,
)


def _policy(conn: Any) -> None:
    """The display switch on (it ships off), so a blurb the suppression did not stop would show."""
    conn.execute(
        "INSERT INTO policy_config (key, value, changed_by) VALUES ('display_publisher_description', 'true', 'test'), "
        "('blurb_cap_chars', '200', 'test') ON CONFLICT (key) DO UPDATE SET value = excluded.value"
    )


@pytest.fixture
def corpus(db: Database) -> dict[str, Any]:
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        _policy(conn)
        now: datetime = scalar(conn, "SELECT now()")
        ids: list[UUID] = []
        keys: list[str] = []
        for k, domain in enumerate(DOMAINS):
            o = outlet(conn, domain)
            docs = [Doc(f"Harbor ferry schedule {domain} {i}", now - timedelta(hours=5 * i + k + 1), BODY,
                        description=f"A short note on the ferry schedule, number {i}.", url_key=_key(k, i))
                    for i in range(PER_OUTLET)]  # fmt: skip
            ids += put(conn, o, docs)
            keys += [d.url_key or "" for d in docs]
    return {"ids": ids, "keys": keys}


def _apply(db: Database, requests: list[Suppression]) -> None:
    async def body() -> None:
        async with await connect(as_api(db.dsn)) as conn:
            for request in requests:
                await apply_suppression(conn, request)

    run(body())


def _undo(db: Database) -> None:
    """Between examples only: the rows go under the retention purge's setting and the documents return as stored."""
    with db.connect() as conn, conn.transaction():
        conn.execute("SET LOCAL app.retention_purge = 'on'")
        conn.execute("DELETE FROM suppressions")
        changed = "SELECT document_id FROM documents WHERE status <> 'live' OR ai_input <> 'allow' OR NOT blurb_allowed"
        touched = [r[0] for r in rows_of(conn, changed)]
        conn.execute(
            "UPDATE documents SET status = 'live', removed_at = NULL, ai_input = 'allow', ai_input_basis = 'default', "
            "blurb_allowed = true WHERE document_id = ANY (%s)",
            [touched],
        )
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [touched])
        conn.execute("DELETE FROM search_sets")


def _node_id(edge: dict[str, Any]) -> UUID:
    return UUID(edge["node"]["document_id"].removeprefix("doc_"))


def _searcher(db: Database, surface: str, case: Case) -> Any:
    """EP-01 over REST, or ``search_news`` over MCP (M4a.5: the façade runs the same engine, and its
    ``structuredContent`` is the REST body): a page by its cursor (None: the first)."""
    app = create_app(clock=FakeClock(NOW), keys=fixture_keys(), services=search_services(db.dsn),
                     mcp_hosts=(TEST_HOST,))  # fmt: skip
    if surface == "rest":
        c = client(app)
        params: dict[str, str | int] = {"q": QUERY, "retrieval": case.mode, "sort": case.sort, "first": case.first}

        def rest(after: str | None) -> dict[str, Any]:
            response = c.get("/v1/search", params={**params, **({"after": after} if after else {})})
            assert response.status_code == 200, response.text
            body: dict[str, Any] = response.json()
            return body

        return rest
    arguments = {"query": QUERY, "retrieval": case.mode, "sort": case.sort, "limit": case.first}

    def mcp(after: str | None) -> dict[str, Any]:
        result = call_tool(app, FIXTURE_KEY, "search_news", {**arguments, **({"cursor": after} if after else {})})
        assert not result.is_error and result.structured_content is not None, result
        body: dict[str, Any] = result.structured_content
        return body

    return mcp


@settings(max_examples=30, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.function_scoped_fixture])  # fmt: skip
@given(case=CASES)
@example(case=PLAIN)
@example(case=MIXED)
@pytest.mark.parametrize("surface", ["rest", "mcp"])
def test_no_suppressed_document_is_served_on_any_page(
    db: Database, corpus: dict[str, Any], case: Case, surface: str
) -> None:
    ids, keys = corpus["ids"], corpus["keys"]
    index = {d: i for i, d in enumerate(ids)}
    before = [s for s in case.supps if not s.between]
    try:
        _apply(db, [Suppression(s.scope(ids, keys), s.effect, SuppressionBasis.POLICY, "test") for s in before])
        page = _searcher(db, surface, case)
        body = page(None)
        pages = [(body, before)]
        later = [s for s in case.supps if s.between]
        _apply(db, [Suppression(s.scope(ids, keys), s.effect, SuppressionBasis.POLICY, "test") for s in later])
        while body["page_info"]["has_next_page"]:
            body = page(body["page_info"]["end_cursor"])
            pages.append((body, case.supps))
        with db.connect() as conn:
            ranked: list[UUID] = scalar(conn, "SELECT document_ids FROM search_sets ORDER BY created_at DESC LIMIT 1")
        served: list[UUID] = []
        for page, active in pages:
            for edge in page["edges"]:
                d = _node_id(edge)
                i = index[d]
                covering = {s.effect for s in active if s.covers(i, keys)}
                node = edge["node"]
                assert REMOVE not in covering, f"a removed document was served: {keys[i]}"
                if AI_OFF in covering:
                    assert node["rights"]["ai_input"] == "deny" and node["summary"] is None, keys[i]
                    assert node["summary_status"] == "ai_input_denied"
                else:
                    assert node["rights"]["ai_input"] == "allow", keys[i]
                if BLURB_OFF in covering:
                    assert node["publisher_blurb"] is None, keys[i]
                else:
                    assert node["publisher_blurb"], keys[i]  # the switch is on: the check above is not vacuous
                served.append(d)
        removed_first = {
            ids[i] for i in range(len(ids)) if any(s.covers(i, keys) for s in before if s.effect is REMOVE)
        }
        assert not removed_first & set(ranked), "the candidate queries ranked a removed document"
        removed_all = {ids[i] for i in range(len(ids)) if any(s.covers(i, keys) for s in case.supps
                                                                if s.effect is REMOVE)}  # fmt: skip
        first_page = {_node_id(e) for e in pages[0][0]["edges"]}
        assert set(served) == (set(ranked) - removed_all) | first_page  # every other ranked document is served
        assert len(served) == len(set(served))
        if case == PLAIN:
            assert len(served) == len(ids)
    finally:
        _undo(db)


# ---- suppressed is unknown: the response-shape diff -----------------------------------------------------------------

_SHARED = [UUID(f"01900000-0000-7000-8000-{n:012x}") for n in range(1, 9)]
_EXTRA = UUID("01900000-0000-7000-8000-0000000000ff")
# What differs between two identical requests to one database: the set's id and cursors, and the times read from the
# request's clock (the window's start, freshness, the set's expiry), which move with the second the request ran in.
_VOLATILE = re.compile(r"(set|cursor|request|expires_at|window_start|ingested_through)", re.IGNORECASE)


def _shape_corpus(db: Database, with_extra: bool) -> None:
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        _policy(conn)
        now: datetime = scalar(conn, "SELECT date_trunc('hour', now())")
        o = outlet(conn, "north.example")
        docs = [Doc(f"Harbor ferry schedule {i}", now - timedelta(hours=i + 2), BODY,
                    description=f"A short note {i}.", document_id=d, url_key=f"north.example/city/story-{i}")
                for i, d in enumerate(_SHARED)]  # fmt: skip
        if with_extra:  # the newest and most relevant: it would lead page 1
            docs.insert(0, Doc("Harbor ferry schedule harbor ferry schedule", now - timedelta(hours=1), BODY,
                               description="The extra note.", document_id=_EXTRA,
                               url_key="north.example/city/story-extra"))  # fmt: skip
        put(conn, o, docs)
        if not with_extra:  # the same clock value as the other clone
            conn.execute("UPDATE ingest_clock SET seq = seq + 1")


def _normalised(value: Any) -> Any:
    """The response without what differs between any two requests (``_VOLATILE``)."""
    if isinstance(value, dict):
        return {k: ("<volatile>" if _VOLATILE.search(k) and isinstance(v, str) else _normalised(v))
                for k, v in value.items()}  # fmt: skip
    if isinstance(value, list):
        return [_normalised(v) for v in value]
    return value


def test_a_removed_document_answers_exactly_like_one_that_never_existed(db: Database, db2: Database) -> None:
    _shape_corpus(db, with_extra=True)
    _shape_corpus(db2, with_extra=False)
    _apply(db, [Suppression(Scope.document(_EXTRA), REMOVE, SuppressionBasis.DMCA_NOTICE, "test")])
    responses = []
    for database in (db, db2):
        c = client(create_app(clock=FakeClock(NOW), keys=fixture_keys(), services=search_services(database.dsn)))
        requests: list[dict[str, str | int]] = [
            {"q": QUERY, "first": 3},
            {"q": "extra note", "first": 3},
            {"q": QUERY, "sort": "newest"},
        ]
        for params in requests:
            r = c.get("/v1/search", params=params)
            headers = {k: v for k, v in r.headers.items() if k not in ("date", "episteme-request-id")}
            responses.append((r.status_code, _normalised(r.json()), headers))
    suppressed, unknown = responses[:3], responses[3:]
    assert suppressed == unknown
    assert all(str(_EXTRA) not in json.dumps(r[1]) for r in suppressed)
    assert [len(r[1]["edges"]) for r in suppressed] == [3, 3, len(_SHARED)]  # not vacuous: the others are served


# ---- never 451 ------------------------------------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[2]


def test_no_451_in_the_problem_registry_the_openapi_document_or_the_code() -> None:
    """§2.8: a suppressed document answers like an unknown id, and HTTP 451 is never used."""
    assert all(p.status != 451 for p in PROBLEMS.values())
    served = client().get("/v1/openapi.json")
    assert served.status_code == 200
    for document in (served.text, *(p.read_text() for p in sorted((ROOT / "docs" / "api").glob("openapi-*.json")))):
        assert not re.search(r"\b451\b", document)
    hits = [
        f"{path.relative_to(ROOT)}:{n}"
        for path in sorted((ROOT / "es").rglob("*.py"))
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"\b451\b|UNAVAILABLE_FOR_LEGAL_REASONS", line)
    ]
    assert hits == []
