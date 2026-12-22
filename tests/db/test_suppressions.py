"""Suppressions on a migrated clone (``es.db.suppressions``; spec Part 02 §2.7, §2.8, Part 03 §3.6.3; REQ-B2-18,
REQ-C1-14, REQ-F2-07, REQ-F2-08; M1.7b AC-1; 17_F2 F5 and its section 8).

The writer runs as ``es_api``, the role M4b.4's commands connect as; the checks read as the owner. Documents are
synthetic rows over the test registry's reserved names (I-6), one per scope case: the host and a subdomain of it, a
path prefix and a path that only shares its first characters, a query string, and a host that ends with the same
letters without being a subdomain.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es import ids
from es.db.rights_lock import take_rights_lock
from es.db.suppressions import (
    Applied,
    Lifted,
    Scope,
    Suppression,
    SuppressionError,
    active_suppressions,
    apply_suppression,
    lift_suppressions,
    write_lift,
    write_suppression,
)
from es.domain.rights import SuppressionBasis as Basis
from es.domain.rights import SuppressionEffect as Effect
from es.ingest import rights
from es.ingest.rights import RIGHTS_COMPONENT
from es.ingest.signals import meta_signals
from es.registry import loader
from es.worker.queue import LockOrderError
from tests.db.jobs import connect
from tests.db.retention_rows import stored_file
from tests.db.rights_rows import document_state, store_document
from tests.support.database import Database
from tests.support.pipeline import run
from tests.support.registry import fixture_registry
from tests.support.search import scalar

type Conn = psycopg.Connection[Any]

AT = datetime(2026, 1, 1, tzinfo=UTC)
GAZETTE = "gazette.example"
OPTOUT = "index-optout.example"
PATH = "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260101000000-00001.warc.gz"
ACTOR = "test-operator"

# name: (outlet, url_key, page signals)
KEYS: dict[str, tuple[str, str, list[tuple[str, str]]]] = {
    "a": (GAZETTE, "gazette.example/politics/a", []),
    "b": (GAZETTE, "gazette.example/politics-extra/b", []),
    "c": (GAZETTE, "news.gazette.example/c", []),
    "q": (GAZETTE, "gazette.example/politics?id=1", []),
    "n": (GAZETTE, "gazette.example/n", [("robots", "noai")]),
    "x": ("tribune.test", "xgazette.example/x", []),
    "t": ("tribune.test", "tribune.test/t", []),
}


@pytest.fixture
def docs(db: Database, conn: Conn) -> dict[str, UUID]:
    """The test registry loaded and one live document per ``KEYS`` row, each with a summary and a WARC pointer; ``a``
    also has its text, so it is LLM-eligible."""

    async def load() -> None:
        async with await connect(db.dsn) as aconn:
            await loader.load_registry(aconn, fixture_registry(), actor="test")

    run(load())
    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    by_domain = fixture_registry().by_domain()
    file_id = stored_file(conn, 1, path=PATH)
    out: dict[str, UUID] = {}
    for i, (name, (domain, key, page)) in enumerate(KEYS.items()):
        record = rights.resolve(by_domain[domain].outlet_rights(1, loaded_at), meta_signals(page, AT), rights_vid=vid)
        out[name] = store_document(conn, domain, record, name, url_key=key)
        conn.execute(
            "UPDATE documents SET origin_file_id = %s, origin_offset = %s, origin_length = 500 WHERE document_id = %s",
            [file_id, 1000 * (i + 1), out[name]],
        )
    conn.execute("INSERT INTO document_texts (document_id, body) VALUES (%s, 'A synthetic body.')", [out["a"]])
    return out


def _accepted(conn: Conn, kind: str) -> str:
    """An accepted ``legal_requests`` row to cite (M4b.4: a ``request_ref`` names one, §8.10)."""
    row = conn.execute("INSERT INTO legal_requests (request_id, kind, state) VALUES (uuidv7(), %s, 'accepted') "
                       "RETURNING request_id", [kind]).fetchone()  # fmt: skip
    assert row is not None
    return str(row[0])


def _apply(db: Database, request: Suppression) -> Applied:
    async def body() -> Applied:
        async with await connect(db.dsn_as("es_api")) as aconn:
            return await apply_suppression(aconn, request)

    result: Applied = run(body())
    return result


def _lift(db: Database, lifted: Sequence[UUID], **kw: Any) -> Lifted:
    async def body() -> Lifted:
        async with await connect(db.dsn_as("es_api")) as aconn:
            return await lift_suppressions(aconn, lifted, actor=ACTOR, **kw)

    result: Lifted = run(body())
    return result


def _req(
    scope: Scope, effect: Effect = Effect.REMOVE, basis: Basis = Basis.PUBLISHER_REQUEST, **kw: Any
) -> Suppression:
    return Suppression(scope, effect, basis, ACTOR, **kw)


def _covered(db: Database, document_id: UUID) -> list[str]:
    """The effects of the active rows covering one stored document, read the way ingest and the lift read them."""

    async def body() -> list[str]:
        async with await connect(db.dsn_as("es_api")) as aconn:
            row = await (
                await aconn.execute("SELECT url_key, url_key_hash FROM documents WHERE document_id = %s", [document_id])
            ).fetchone()
            assert row is not None
            found = await active_suppressions(aconn, row[0], bytes(row[1]), document_id)
            return sorted(s.effect.value for s in found)

    result: list[str] = run(body())
    return result


def _row(conn: Conn, suppression_id: UUID) -> dict[str, Any]:
    cur = conn.execute("SELECT * FROM suppressions WHERE suppression_id = %s", [suppression_id])
    names = [c.name for c in cur.description or ()]
    row = cur.fetchone()
    assert row is not None
    return dict(zip(names, row, strict=True))


def _audits(conn: Conn, action: str) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT actor, object_id, old_value, new_value FROM audit_log WHERE action = %s ORDER BY audit_id", [action]
    ).fetchall()


def _blurb(conn: Conn, document_id: UUID) -> bool:
    return bool(scalar(conn, "SELECT blurb_allowed FROM documents WHERE document_id = %s", [document_id]))


def _pointer(conn: Conn, document_id: UUID) -> tuple[str, int, int]:
    row = conn.execute(
        "SELECT f.path, d.origin_offset, d.origin_length FROM documents d JOIN ingest_files f "
        "ON f.file_id = d.origin_file_id WHERE d.document_id = %s",
        [document_id],
    ).fetchone()
    assert row is not None
    return (row[0], row[1], row[2])


# ---- scopes: what a row covers, read in both directions ------------------------------------------------------------

SCOPES: list[tuple[str, Callable[[dict[str, UUID]], Scope], set[str]]] = [
    ("document", lambda d: Scope.document(d["a"]), {"a"}),
    ("url_key", lambda _d: Scope.url("gazette.example/politics/a"), {"a"}),
    ("host and its subdomains", lambda _d: Scope.host("Gazette.Example."), {"a", "b", "c", "q", "n"}),
    ("a subdomain alone", lambda _d: Scope.host("news.gazette.example"), {"c"}),
    ("prefix at a / boundary", lambda _d: Scope.host_prefix(GAZETTE, "/politics"), {"a", "q"}),
    ("prefix with a trailing /", lambda _d: Scope.host_prefix(GAZETTE, "/politics/"), {"a", "q"}),
    ("the root prefix", lambda _d: Scope.host_prefix(GAZETTE, "/"), {"a", "b", "q", "n"}),
    ("a whole path as prefix", lambda _d: Scope.host_prefix(GAZETTE, "/politics/a"), {"a"}),
    ("another host", lambda _d: Scope.host("tribune.test"), {"t"}),
]


@pytest.mark.parametrize("case", SCOPES, ids=[c[0] for c in SCOPES])
def test_each_scope_covers_its_documents_and_the_covering_read_agrees(
    db: Database, conn: Conn, docs: dict[str, UUID], case: tuple[str, Callable[[dict[str, UUID]], Scope], set[str]]
) -> None:
    """§2.8: a host covers itself and its subdomains (not a host that merely ends with its letters); a path prefix
    matches at a ``/`` boundary or before a query. The write's scope query and ingest's covering read are one rule
    read from two sides: they agree on every stored document."""
    name_of_case, scope, expected = case
    applied = _apply(db, _req(scope(docs), Effect.AI_OFF))
    names = {v: k for k, v in docs.items()}
    assert {names[d] for d in applied.documents} == expected, name_of_case
    for name, document_id in docs.items():
        assert _covered(db, document_id) == (["ai_off"] if name in expected else []), name
        state = document_state(conn, document_id)
        if name in expected:
            assert (state["ai_input"], state["basis"], state["summaries"]) == ("deny", "suppression", 0)
        else:
            assert state["summaries"] == 1


def test_a_url_key_row_covers_a_key_not_yet_stored(db: Database, docs: dict[str, UUID]) -> None:
    """A ``url_key`` row may name a page never ingested: it covers nothing stored now and blocks the key later."""
    applied = _apply(db, _req(Scope.url("gazette.example/later"), basis=Basis.DMCA_NOTICE))
    assert (applied.documents, applied.pointer) == ((), False)

    async def body() -> list[str]:
        async with await connect(db.dsn_as("es_api")) as aconn:
            key = "gazette.example/later"
            return [s.effect.value for s in await active_suppressions(aconn, key, ids.url_key_hash(key), None)]

    assert run(body()) == ["remove"]


# ---- effects: one transaction with the row and its audit (REQ-F2-07; 17_F2 F5) -------------------------------------


@pytest.mark.parametrize("effect", list(Effect))
def test_each_effect_lands_with_the_row_and_its_audit_and_touches_nothing_else(
    db: Database, conn: Conn, docs: dict[str, UUID], effect: Effect
) -> None:
    before = {k: document_state(conn, d) for k, d in docs.items()}
    assert scalar(conn, "SELECT count(*) FROM llm_eligible_documents WHERE document_id = %s", [docs["a"]]) == 1
    applied = _apply(db, _req(Scope.document(docs["a"]), effect, reason="publisher asked"))
    assert applied.documents == (docs["a"],)
    after = document_state(conn, docs["a"])
    listable = scalar(conn, "SELECT count(*) FROM listable_documents WHERE document_id = %s", [docs["a"]])
    eligible = scalar(conn, "SELECT count(*) FROM llm_eligible_documents WHERE document_id = %s", [docs["a"]])
    if effect is Effect.REMOVE:
        assert (after["status"], after["docs_listable"], after["text_listable"], after["summaries"]) == (
            "removed", False, False, 0,
        )  # fmt: skip
        assert scalar(conn, "SELECT removed_at IS NOT NULL FROM documents WHERE document_id = %s", [docs["a"]])
        assert (listable, eligible, applied.summaries_deleted) == (0, 0, 1)
    elif effect is Effect.AI_OFF:
        assert (after["status"], after["docs_listable"], after["ai_input"], after["basis"]) == (
            "live", True, "deny", "suppression",
        )  # fmt: skip
        assert (after["docs_ai_input"], after["summaries"], listable, eligible) == (False, 0, 1, 0)
    else:  # the declared description stays stored and is never shown (Q-88); the summary is not the blurb
        assert (after["status"], after["docs_listable"], after["summaries"], listable) == ("live", True, 1, 1)
        assert _blurb(conn, docs["a"]) is False
        assert applied.summaries_deleted == 0
    for name in docs.keys() - {"a"}:
        assert document_state(conn, docs[name]) == before[name], name
    [(actor, object_id, old, new)] = _audits(conn, "suppression.apply")
    assert (actor, object_id, old) == (ACTOR, str(applied.suppression_id), None)
    assert new == {"scope": "document", "effect": effect.value, "basis": "publisher_request", "documents": 1,
                   "reason": "publisher asked", "pointer": effect is Effect.REMOVE, "erased": 0}  # fmt: skip


def test_the_row_the_effect_and_the_audit_commit_together_or_not_at_all(
    db: Database, conn: Conn, docs: dict[str, UUID]
) -> None:
    """Another session sees the document listable until the writer commits, and not after; a transaction that rolls
    back leaves no row, no effect and no audit (§3.6.3: one transaction)."""

    def seen() -> tuple[Any, ...]:
        return (
            scalar(conn, "SELECT count(*) FROM listable_documents WHERE document_id = %s", [docs["a"]]),
            scalar(conn, "SELECT count(*) FROM suppressions"),
            scalar(conn, "SELECT count(*) FROM audit_log WHERE action LIKE 'suppression.%%'"),
            scalar(conn, "SELECT count(*) FROM summaries WHERE document_id = %s", [docs["a"]]),
        )

    class Rollback(Exception):
        pass

    async def body(commit: bool) -> tuple[Any, ...]:
        async with await connect(db.dsn_as("es_api")) as aconn:
            try:
                async with aconn.transaction():
                    await take_rights_lock(aconn, exclusive=True)
                    await write_suppression(aconn, _req(Scope.document(docs["a"])))
                    inside = seen()
                    if not commit:
                        raise Rollback
            except Rollback:
                pass
            return inside

    assert run(body(commit=False)) == (1, 0, 0, 1)
    assert seen() == (1, 0, 0, 1)
    assert document_state(conn, docs["a"])["status"] == "live"
    assert run(body(commit=True)) == (1, 0, 0, 1)  # uncommitted: invisible to the other session
    assert seen() == (0, 1, 1, 0)


def test_a_suppression_is_append_only_outside_the_retention_flag(
    db: Database, conn: Conn, docs: dict[str, UUID]
) -> None:
    """REQ-F2-07: UPDATE and DELETE of a row the function wrote are refused, for the owner too; only the retention
    purge's setting deletes (the pointer erase is the Q-73 case below)."""
    applied = _apply(db, _req(Scope.document(docs["a"]), basis=Basis.DMCA_NOTICE))
    for statement in (
        "UPDATE suppressions SET reason = 'edited' WHERE suppression_id = %s",
        "UPDATE suppressions SET effective_at = now() + interval '1 day' WHERE suppression_id = %s",
        "UPDATE suppressions SET origin_path = NULL, origin_offset = NULL, origin_length = NULL "
        "WHERE suppression_id = %s",
        "DELETE FROM suppressions WHERE suppression_id = %s",
    ):
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            conn.execute(statement, [applied.suppression_id])
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute("DELETE FROM audit_log WHERE action = 'suppression.apply'")
    with psycopg.connect(db.dsn_as("es_worker")) as worker, worker.transaction():
        worker.execute("SET LOCAL app.retention_purge = 'on'")
        assert worker.execute("DELETE FROM suppressions WHERE suppression_id = %s",
                              [applied.suppression_id]).rowcount == 1  # fmt: skip


# ---- the put-back pointer (§2.7; REQ-F2-08; Q-69, Q-73) -------------------------------------------------------------

POINTERS: list[tuple[str, Callable[[dict[str, UUID]], Suppression], str | None]] = [
    ("remove, document", lambda d: _req(Scope.document(d["a"])), "a"),
    ("remove, url_key", lambda _d: _req(Scope.url("gazette.example/politics/a"), basis=Basis.DMCA_NOTICE), "a"),
    ("remove, policy", lambda d: _req(Scope.document(d["a"]), basis=Basis.POLICY), "a"),
    ("remove, an unstored url_key", lambda _d: _req(Scope.url("gazette.example/none")), None),
    ("ai_off", lambda d: _req(Scope.document(d["a"]), Effect.AI_OFF), None),
    ("blurb_off", lambda _d: _req(Scope.url("gazette.example/politics/a"), Effect.BLURB_OFF), None),
    ("remove, host", lambda _d: _req(Scope.host(GAZETTE)), None),
    ("remove, host_prefix", lambda _d: _req(Scope.host_prefix(GAZETTE, "/politics")), None),
    ("remove, privacy_request", lambda d: _req(Scope.document(d["a"]), basis=Basis.PRIVACY_REQUEST), None),
    ("remove, legal_order", lambda _d: _req(Scope.url("gazette.example/politics/a"), basis=Basis.LEGAL_ORDER), None),
]


@pytest.mark.parametrize("case", POINTERS, ids=[c[0] for c in POINTERS])
def test_only_a_remove_of_one_document_or_url_on_an_allowed_basis_keeps_the_pointer(
    db: Database,
    conn: Conn,
    docs: dict[str, UUID],
    case: tuple[str, Callable[[dict[str, UUID]], Suppression], str | None],
) -> None:
    name, request_of, kept = case
    applied = _apply(db, request_of(docs))
    row = _row(conn, applied.suppression_id)
    pointer = (row["origin_path"], row["origin_offset"], row["origin_length"])
    if kept is None:
        assert (applied.pointer, pointer) == (False, (None, None, None)), name
    else:
        assert (applied.pointer, pointer) == (True, _pointer(conn, docs[kept])), name
        assert row["scope_hash"] == ids.url_key_hash(KEYS[kept][1])
    # A row of one document or URL names the stored document's id, so put-back mints it again (§3.3); none unstored.
    if row["scope"] in ("document", "url_key"):
        stored = scalar(conn, "SELECT document_id FROM documents WHERE url_key_hash = %s", [row["scope_hash"]])
        assert row["scope_document_id"] == stored, name


def test_a_privacy_request_erases_the_earlier_pointers_of_its_hash_with_one_audit_row_each(
    db: Database, conn: Conn, docs: dict[str, UUID]
) -> None:
    """Q-73 through the function as ``es_api``: the request's row, the erase of every other row of its ``scope_hash``
    that holds a pointer and one ``suppression.erase_pointer`` row each commit together; nothing else on those rows
    changes; a row of another hash keeps its pointer; while the request is active a new row of that hash keeps none."""
    first = _apply(db, _req(Scope.document(docs["a"]), basis=Basis.DMCA_NOTICE))
    second = _apply(db, _req(Scope.url("gazette.example/politics/a"), basis=Basis.POLICY))
    other = _apply(db, _req(Scope.document(docs["t"]), basis=Basis.DMCA_NOTICE))
    assert first.pointer and second.pointer and other.pointer
    before = {s: _row(conn, s) for s in (first.suppression_id, second.suppression_id)}
    ref = _accepted(conn, "privacy_request")
    privacy = _apply(db, _req(Scope.url("gazette.example/politics/a"), basis=Basis.PRIVACY_REQUEST,
                              request_ref=ref))  # fmt: skip
    assert (privacy.pointer, set(privacy.erased)) == (False, {first.suppression_id, second.suppression_id})
    nulls = {"origin_path": None, "origin_offset": None, "origin_length": None}
    for s, old in before.items():
        assert _row(conn, s) == old | nulls
    assert _row(conn, other.suppression_id)["origin_path"] == PATH
    erasures = _audits(conn, "suppression.erase_pointer")
    assert sorted(e[1] for e in erasures) == sorted(str(s) for s in before)
    assert {(e[0], str(e[2]), str(e[3])) for e in erasures} == {
        (ACTOR, str({"pointer": True}), str({"pointer": False, "erased_by": str(privacy.suppression_id)}))
    }
    [*_, last] = _audits(conn, "suppression.apply")
    assert (last[1], last[3]["erased"], last[3]["request_ref"]) == (str(privacy.suppression_id), 2, ref)
    later = _apply(db, _req(Scope.document(docs["a"]), basis=Basis.PUBLISHER_REQUEST))
    assert later.pointer is False and _row(conn, later.suppression_id)["origin_path"] is None


def test_a_host_scope_legal_order_erases_nothing(db: Database, conn: Conn, docs: dict[str, UUID]) -> None:
    """A host-scope order has no ``scope_hash`` (17_F2 section 8): the rows under it keep their pointers."""
    kept = _apply(db, _req(Scope.document(docs["b"]), basis=Basis.DMCA_NOTICE))
    order = _apply(db, _req(Scope.host(GAZETTE), basis=Basis.LEGAL_ORDER))
    assert order.erased == () and docs["b"] in order.documents
    assert _row(conn, kept.suppression_id)["origin_path"] == PATH
    assert _audits(conn, "suppression.erase_pointer") == []


# ---- refusals: the lock, the text, the scope ------------------------------------------------------------------------


@pytest.mark.parametrize("held", [None, "shared"])
def test_the_write_and_the_lift_refuse_without_the_rights_lock_held_exclusively(
    db: Database, conn: Conn, docs: dict[str, UUID], held: str | None
) -> None:
    applied = _apply(db, _req(Scope.document(docs["a"]), Effect.AI_OFF))

    async def body() -> None:
        async with await connect(db.dsn_as("es_api")) as aconn:
            for call in (
                lambda: write_suppression(aconn, _req(Scope.document(docs["b"]))),
                lambda: write_lift(aconn, [applied.suppression_id], actor=ACTOR),
            ):
                async with aconn.transaction():
                    if held:
                        await take_rights_lock(aconn, exclusive=False)
                    with pytest.raises(LockOrderError, match="exclusively"):
                        await call()

    run(body())
    assert scalar(conn, "SELECT count(*) FROM suppressions") == 1
    assert document_state(conn, docs["b"])["status"] == "live"


@pytest.mark.parametrize(
    "build",
    [
        lambda: Scope.url("https://gazette.example/a"),
        lambda: Scope.url(""),
        lambda: Scope.host("gazette"),
        lambda: Scope.host("gazette.example/politics"),
        lambda: Scope.host("gazette.example:8080"),
        lambda: Scope.host_prefix(GAZETTE, "politics"),
        lambda: Scope.host_prefix(GAZETTE, "/politics?id=1"),
    ],
)
def test_a_malformed_scope_is_refused(build: Callable[[], Scope]) -> None:
    with pytest.raises(SuppressionError):
        build()


@pytest.mark.parametrize(
    "request_of",
    [
        lambda d: _req(Scope.document(d["a"]), reason="see https://gazette.example/politics/a"),
        lambda d: _req(Scope.document(d["a"]), reason="see gazette.example/politics/a"),
        lambda d: _req(Scope.document(d["a"]), reason="two\nlines"),
        lambda d: _req(Scope.document(d["a"]), request_ref="x" * 201),
        lambda d: Suppression(Scope.document(d["a"]), Effect.REMOVE, Basis.POLICY, "  "),
        lambda _d: _req(Scope.document(UUID("01900000-0000-7000-8000-00000000dead"))),
    ],
)
def test_a_refused_write_writes_nothing(
    db: Database, conn: Conn, docs: dict[str, UUID], request_of: Callable[[dict[str, UUID]], Suppression]
) -> None:
    """The row outlives the content: no URL, no multi-line text in its free fields (§2.8); a ``document`` scope
    names a stored document (an unstored page is suppressed by its ``url_key``)."""
    with pytest.raises(SuppressionError):
        _apply(db, request_of(docs))
    assert scalar(conn, "SELECT count(*) FROM suppressions") == 0
    assert document_state(conn, docs["a"])["status"] == "live"


# ---- the lift (§2.8 "Lift and put-back"; §3.5.1) --------------------------------------------------------------------


def test_a_lift_returns_a_removed_document_live_with_a_new_clock_value(
    db: Database, conn: Conn, docs: dict[str, UUID]
) -> None:
    seq = scalar(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [docs["a"]])
    removed = _apply(db, _req(Scope.document(docs["a"]), basis=Basis.DMCA_NOTICE, reason="notice"))
    assert _covered(db, docs["a"]) == ["remove"]
    ref = _accepted(conn, "other")
    lifted = _lift(db, [removed.suppression_id], reason="counter-notice", request_ref=ref)
    assert (lifted.documents, lifted.restored, lifted.putback) == ((docs["a"],), (docs["a"],), ())
    state = document_state(conn, docs["a"])
    assert (state["status"], state["docs_listable"], state["text_listable"]) == ("live", True, True)
    new_seq, removed_at = conn.execute(
        "SELECT ingest_seq, removed_at FROM documents WHERE document_id = %s", [docs["a"]]
    ).fetchone() or (None, None)
    assert new_seq > seq and removed_at is None
    assert new_seq == scalar(conn, "SELECT seq FROM ingest_clock")
    assert _covered(db, docs["a"]) == []
    lift_row, lifted_row = _row(conn, lifted.suppression_id), _row(conn, removed.suppression_id)
    assert (lift_row["is_lift"], lift_row["lifts"], lift_row["origin_path"]) == (True, [removed.suppression_id], None)
    assert {k: lift_row[k] for k in ("scope", "effect", "basis", "scope_hash", "scope_document_id")} == {
        k: lifted_row[k] for k in ("scope", "effect", "basis", "scope_hash", "scope_document_id")
    }
    assert lifted_row["origin_path"] == PATH  # the lifted row is unchanged (append-only)
    [(actor, object_id, _, new)] = _audits(conn, "suppression.lift")
    assert (actor, object_id, new["lifts"], new["restored"], new["putback"], new["request_ref"]) == (
        ACTOR, str(lifted.suppression_id), [str(removed.suppression_id)], 1, 0, ref,
    )  # fmt: skip


def test_a_lift_returns_a_document_that_never_had_a_clock_value_to_pending(
    db: Database, conn: Conn, docs: dict[str, UUID]
) -> None:
    with conn.transaction():
        conn.execute("UPDATE documents SET status = 'pending', ingest_seq = NULL WHERE document_id = %s", [docs["b"]])
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[docs["b"]]])
    removed = _apply(db, _req(Scope.url("gazette.example/politics-extra/b")))
    assert document_state(conn, docs["b"])["status"] == "removed"
    lifted = _lift(db, [removed.suppression_id])
    assert lifted.restored == (docs["b"],)
    state = conn.execute(
        "SELECT status::text, ingest_seq FROM documents WHERE document_id = %s", [docs["b"]]
    ).fetchone()
    assert state == ("pending", None)
    assert document_state(conn, docs["b"])["docs_listable"] is False


def test_a_document_another_active_remove_covers_stays_removed(db: Database, conn: Conn, docs: dict[str, UUID]) -> None:
    own = _apply(db, _req(Scope.document(docs["a"]), basis=Basis.DMCA_NOTICE))
    host = _apply(db, _req(Scope.host(GAZETTE), basis=Basis.POLICY))
    lifted = _lift(db, [own.suppression_id])
    assert lifted.restored == ()
    assert document_state(conn, docs["a"])["status"] == "removed"
    assert _covered(db, docs["a"]) == ["remove"]
    _lift(db, [host.suppression_id])
    assert {document_state(conn, docs[n])["status"] for n in ("a", "b", "c", "q", "n")} == {"live"}


def test_an_index_opt_out_keeps_a_lifted_document_removed(db: Database, conn: Conn, docs: dict[str, UUID]) -> None:
    """A lift resolves afresh: an outlet whose registry row still says ``search=no`` keeps its document out."""
    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    outlet = fixture_registry().by_domain()[OPTOUT].outlet_rights(1, loaded_at)
    held = store_document(conn, OPTOUT, rights.resolve(outlet, [], rights_vid=vid), "held")
    row = _apply(db, _req(Scope.host(OPTOUT), basis=Basis.SIGNAL_OPTOUT))
    assert row.documents == (held,)
    lifted = _lift(db, [row.suppression_id])
    assert (lifted.documents, lifted.restored) == ((held,), ())
    assert document_state(conn, held)["status"] == "removed"


def test_a_lift_keeps_a_crawl_blocked_outlets_document_removed_while_another_remove_covers_it(
    db: Database, conn: Conn, docs: dict[str, UUID]
) -> None:
    """The resolver names ``crawl_blocked`` before ``suppressed``; the lift reads the covering rows themselves. A stored
    document of a crawl-blocked outlet stays live by design, so once no ``remove`` covers it, it returns."""
    blocked = "blocked-courier.test"
    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    outlet = fixture_registry().by_domain()[blocked].outlet_rights(1, loaded_at)
    doc = store_document(conn, blocked, rights.resolve(outlet, [], rights_vid=vid), "story")
    own = _apply(db, _req(Scope.document(doc), basis=Basis.DMCA_NOTICE))
    host = _apply(db, _req(Scope.host(blocked), basis=Basis.POLICY))
    assert _lift(db, [own.suppression_id]).restored == ()
    state = document_state(conn, doc)
    assert (state["status"], state["docs_listable"]) == ("removed", False)
    assert _lift(db, [host.suppression_id]).restored == (doc,)
    assert document_state(conn, doc)["status"] == "live"


def test_a_host_is_matched_in_its_idna_form() -> None:
    assert Scope.host("Bücher.Example.").hostname == "xn--bcher-kva.example"
    assert Scope.host_prefix("BÜCHER.example", "/a/").path_prefix == "/a"


def test_lifting_ai_off_and_blurb_off_resolves_afresh(db: Database, conn: Conn, docs: dict[str, UUID]) -> None:
    """The lift may loosen (§2.5: "a lift ... calls resolve afresh"), but not past another active row or the page's own
    signal: ``n``'s ``noai`` keeps it denied."""
    before = {k: document_state(conn, docs[k]) for k in ("a", "n")}
    own = _apply(db, _req(Scope.document(docs["a"]), Effect.AI_OFF))
    host = _apply(db, _req(Scope.host(GAZETTE), Effect.AI_OFF))
    blurb = _apply(db, _req(Scope.host_prefix(GAZETTE, "/politics"), Effect.BLURB_OFF))
    assert not _blurb(conn, docs["a"]) and not _blurb(conn, docs["q"]) and _blurb(conn, docs["b"])
    _lift(db, [own.suppression_id])
    assert document_state(conn, docs["a"])["ai_input"] == "deny"  # the host row still holds
    _lift(db, [host.suppression_id])
    for k in ("a", "n"):
        after = document_state(conn, docs[k])
        assert (after["ai_input"], after["basis"]) == (before[k]["ai_input"], before[k]["basis"]), k
    assert (before["a"]["ai_input"], before["n"]["basis"]) == ("allow", "page_signal")
    assert document_state(conn, docs["a"])["docs_ai_input"] is True
    _lift(db, [blurb.suppression_id])
    assert _blurb(conn, docs["a"]) and _blurb(conn, docs["q"])


def test_a_lift_refuses_what_it_cannot_lift(db: Database, conn: Conn, docs: dict[str, UUID]) -> None:
    one = _apply(db, _req(Scope.document(docs["a"]), Effect.AI_OFF))
    two = _apply(db, _req(Scope.document(docs["a"]), Effect.BLURB_OFF))
    three = _apply(db, _req(Scope.document(docs["b"]), Effect.AI_OFF))
    lift = _lift(db, [one.suppression_id])
    count = scalar(conn, "SELECT count(*) FROM suppressions")
    for lifted, message in (
        ([], "one or more"),
        ([two.suppression_id, two.suppression_id], "distinct"),
        ([UUID("01900000-0000-7000-8000-00000000beef")], "no suppression"),
        ([lift.suppression_id], "not other lifts"),
        ([one.suppression_id], "already lifted"),
        ([two.suppression_id, three.suppression_id], "one scope and one effect"),
    ):
        with pytest.raises(SuppressionError, match=message):
            _lift(db, lifted)
    assert scalar(conn, "SELECT count(*) FROM suppressions") == count
