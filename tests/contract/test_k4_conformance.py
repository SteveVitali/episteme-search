"""The K4 conformance test of REQ-B1-15 (Part 01 §1.9.3; Part 02 §2.1, §2.2; M1.3 AC-10, AC-4's display half).

Over fixtures with known bodies (``canary.warc.gz``, full-text and paywalled), every surface that exists is called with
the blurb switch off and on: every registry entry; EP-01 (M1.6b) runs a query that matches the fixture pages, so its
hits are checked as document cards; EP-02 and EP-04 (M2.1) are called for every fixture document, and EP-03 for all
of them, 25 ids to a call; EP-06 and, for every document until the day's quota ends, EP-05 (M3.7) call a Claude that
copies every body it is sent. Then:

- no string outside the classes ``metadata``, ``publisher_blurb`` and ``user`` shares a run of k = 10 normalized
  words (the shared normalizer, ``es.guard.verbatim``) with any fixture body;
- every ``metadata`` value equals the stored metadata byte for byte (``title``, ``authors``, ``section``,
  ``source.name``), so no field of that class can carry anything else.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import pytest

from es.api.app import create_app
from es.api.registry import REGISTRY
from es.guard.verbatim import K, grams, words
from tests.db.jobs import connect
from tests.fakes.claude import FakeClaude
from tests.fakes.voyage import FakeVoyage
from tests.pipeline.conftest import archive, client, sleeps, test_clock
from tests.support.api import FIXTURE_ACCOUNT, fixture_keys, rest_registered, url, valid_body, valid_params
from tests.support.api import client as api_client
from tests.support.ask import asking
from tests.support.canary import (
    classified_strings,
    copying,
    ingest_canary_file,
    serve_canary_file,
    set_blurb_switch,
)
from tests.support.canary_pages import canary_pages
from tests.support.database import Database
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import run
from tests.support.sweep import plant_monitor, sweep

__all__ = ["archive", "client", "sleeps", "test_clock"]  # the pipeline layer's fixtures, used here

TEXT_CLASSES = frozenset({"metadata", "publisher_blurb", "user"})
BODIES = [p.body_text for p in canary_pages()]
SEARCH = {"q": "local report", "first": "25"}  # EP-01 over the fixture pages (their titles), M1.6b
DOCUMENT_ENDPOINTS = frozenset({2, 3, 4, 5})  # called per fixture document below (M2.1)
MONITOR_ENDPOINTS = frozenset({8, 9, 10, 11, 12, 13, 14})  # no document on them but EP-13, called below (M4a.2)


def k4_violations(found: Sequence[tuple[str, str, str]], bodies: Sequence[str], k: int = K) -> list[tuple[str, str]]:
    """Every (where, class) whose string outside the text classes shares a run of ``k`` normalized words with a
    body."""
    body_grams = [grams(words(b), k) for b in bodies]
    return [
        (where, cls)
        for cls, where, text in found
        if cls not in TEXT_CLASSES and any(grams(words(text), k) & g for g in body_grams)
    ]


def _documents(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        if isinstance(node.get("document_id"), str) and "title" in node:
            yield node
        for value in node.values():
            yield from _documents(value)
    elif isinstance(node, list):
        for value in node:
            yield from _documents(value)


async def _stored(dsn: str) -> dict[str, tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        rows = await (
            await conn.execute(
                "SELECT d.document_id, d.title, d.authors, d.section, o.name FROM documents d JOIN outlets o "
                "USING (outlet_id)"
            )
        ).fetchall()
    return {f"doc_{r[0]}": (r[1], list(r[2] or []), r[3], r[4]) for r in rows}


def metadata_mismatches(bodies: Sequence[Any], stored: Mapping[str, tuple[Any, ...]]) -> list[str]:
    out = []
    for body in bodies:
        for doc in _documents(body):
            shown = (doc["title"], doc["authors"], doc["section"], doc["source"]["name"])
            if shown != stored[doc["document_id"]]:
                out.append(doc["document_id"])
    return out


@pytest.mark.parametrize("switch", [False, True], ids=["switch-off", "switch-on"])
def test_no_surface_carries_a_body_run_and_metadata_is_stored_metadata(
    db: Database, archive: FixtureServer, client: Any, switch: bool
) -> None:
    serve_canary_file(archive)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    run(set_blurb_switch(db.dsn, switch))
    stored = run(_stored(db.dsn))
    app = create_app(
        registry=REGISTRY, keys=fixture_keys(), **asking(db.dsn, FIXTURE_ACCOUNT, fake=FakeClaude(respond=copying))
    )
    doc, c = app.openapi(), api_client(app)
    calls = [(e.path, c.request(e.method, url(e), params=SEARCH if e.endpoint_id == 1 else valid_params(e),
                              json=valid_body(e)))
             for e in rest_registered() if e.endpoint_id not in DOCUMENT_ENDPOINTS | MONITOR_ENDPOINTS]  # fmt: skip
    with db.connect() as conn:  # EP-13 (M4a.2): a monitor matching every stored document, swept, then polled
        monitor = plant_monitor(conn, FIXTURE_ACCOUNT, "report or notice", retrieval="lexical", watch_from=0)
    sweep(db)
    matches = c.get(f"/v1/monitors/mon_{monitor}/matches", params={"first": 100})
    assert len(matches.json()["edges"]) == len(stored), matches.text
    calls.append(("/v1/monitors/{monitor_id}/matches", matches))
    hits = next(r.json() for path, r in calls if path == "/v1/search")
    assert len(hits["edges"]) >= len(BODIES) - 2  # EP-01's hits are document cards under the same check
    for i in stored:
        calls.append(("/v1/documents/{document_id}", c.get(f"/v1/documents/{i}")))
        calls.append(("/v1/documents/{document_id}/similar", c.get(f"/v1/documents/{i}/similar")))
    ids = list(stored)
    calls += [("/v1/documents", c.get("/v1/documents", params={"ids": ",".join(ids[n : n + 25])}))
              for n in range(0, len(ids), 25)]  # fmt: skip
    assert all(r.status_code == 200 for _, r in calls)
    summaries = [("/v1/documents/{document_id}/summary", c.post(f"/v1/documents/{i}/summary")) for i in stored]
    assert {r.status_code for _, r in summaries} <= {200, 409, 429}  # 409: no summary may be made of it
    calls += [(path, r) for path, r in summaries if r.status_code == 200]
    assert calls[-1][0].endswith("/summary")
    found = [s for path, r in calls for s in classified_strings(doc, r.request.method, path, 200, r.json())]
    assert k4_violations(found, BODIES) == []
    assert metadata_mismatches([r.json() for _, r in calls], stored) == []
    shown = [text for cls, _, text in found if cls == "publisher_blurb"]
    assert bool(shown) is switch  # the blurbs exist exactly when the switch is on


def test_the_k4_check_flags_a_ten_word_run_and_not_a_nine_word_one() -> None:
    """The check itself (a control): a run of k body words in a ``never`` member is a violation, k - 1 is not; the
    text classes are exempt; a metadata value that differs from the stored one is a mismatch."""
    body = BODIES[0]
    run_of = " ".join(words(body)[5 : 5 + K])
    shorter = " ".join(words(body)[5 : 5 + K - 1])
    assert k4_violations([("never", ".data.x", f"Note: {run_of}!")], BODIES) == [(".data.x", "never")]
    assert k4_violations([("generated", ".s", run_of.upper())], BODIES) == [(".s", "generated")]
    assert k4_violations([("never", ".data.x", shorter)], BODIES) == []
    assert k4_violations([(cls, ".t", run_of) for cls in TEXT_CLASSES], BODIES) == []
    card: dict[str, Any] = {
        "document_id": "doc_a",
        "title": "T",
        "authors": [],
        "section": None,
        "source": {"name": "N"},
    }
    assert metadata_mismatches([{"data": card}], {"doc_a": ("T", [], None, "N")}) == []
    assert metadata_mismatches([{"data": card}], {"doc_a": ("T ", [], None, "N")}) == ["doc_a"]
