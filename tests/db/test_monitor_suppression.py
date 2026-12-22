"""Suppressions on the monitor read paths (M4a.2, the REQ-B2-19 late clause; REQ-B1-19; spec Part 02 §2.8
"Enforcement points", Part 07 §7.2 and §7.7, I-2).

The property test applies random suppressions through the one writer (``apply_suppression``, as ``es_api``): some
after publication and before the sweep, some after the sweep and before EP-13 is polled. Then:

- the sweep matched exactly the documents no ``remove`` covered when it ran (it reads ``listable_documents``, so a
  removed document never matches; every other one carries the monitor's word in its title, so each must match);
- EP-13 serves exactly the matches no ``remove`` covers now (a match removed after the sweep is hidden);
- a served document under an ``ai_off`` shows ``ai_input: deny`` and no summary, and under a ``blurb_off`` no blurb
  (the display switch is on here, so a blurb would show);
- a webhook monitor on the same word (M4a.4, the REQ-B2-19 clause's webhook path) is delivered, after the later
  suppressions, exactly the documents EP-13 serves, each card under the same rules: the payload is built at the
  attempt, so a match removed after the sweep is absent from the delivery.

Each example has its own outlets, word and monitor, so the examples share the database without touching each other's
documents. Coverage is computed here from the url_keys, not by the code under test. Synthetic text (I-6).
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from es.db.suppressions import Scope, Suppression, apply_suppression
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ids import IdPrefix, format_id
from es.ingest.embed import seed_space_sync
from tests.db.jobs import connect
from tests.db.search_rows import outlet
from tests.fakes.receiver import Receiver
from tests.support.database import Database
from tests.support.deliveries import HOST, hook, loopback_client, runner, sweep_and_outbox, webhook_monitor
from tests.support.monitors import MonitorWorld, monitor_world
from tests.support.pipeline import record_opt_out, run
from tests.support.search import as_api
from tests.support.shell import db_now, quotas_with
from tests.support.sweep import Doc, matches, plant_monitor, publish_now

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."
OUTLETS = ("north", "south", "east")
SECTIONS = ("/city", "/city-hall", "/sport")
PER_OUTLET = 6
REMOVE, AI_OFF, BLURB_OFF = SuppressionEffect.REMOVE, SuppressionEffect.AI_OFF, SuppressionEffect.BLURB_OFF
_EXAMPLES = itertools.count(1)


@dataclass(frozen=True)
class Supp:
    """One random suppression: ``kind`` with a target (a document index, an outlet index, a section index)."""

    kind: str  # document | url_key | host | subdomain | host_prefix
    target: int
    section: int
    effect: SuppressionEffect
    after_sweep: bool

    def scope(self, ids: list[UUID], keys: list[str], domains: list[str]) -> Scope:
        if self.kind == "document":
            return Scope.document(ids[self.target])
        if self.kind == "url_key":
            return Scope.url(keys[self.target])
        domain = domains[self.target % len(domains)]
        if self.kind == "host":
            return Scope.host(domain)
        if self.kind == "subdomain":
            return Scope.host(f"news.{domain}")
        return Scope.host_prefix(domain, SECTIONS[self.section])

    def covers(self, index: int, keys: list[str], domains: list[str]) -> bool:
        """The rule of §2.8, restated from the url_keys: a host and its subdomains, a prefix at a ``/`` boundary."""
        if self.kind in ("document", "url_key"):
            return index == self.target
        host, _, rest = keys[index].partition("/")
        path, domain = "/" + rest, domains[self.target % len(domains)]
        if self.kind == "host":
            return host == domain or host.endswith("." + domain)
        if self.kind == "subdomain":
            return host == f"news.{domain}"
        prefix = SECTIONS[self.section]
        return host == domain and (path == prefix or path.startswith(prefix + "/"))


SUPPS = st.builds(
    Supp,
    kind=st.sampled_from(["document", "url_key", "host", "subdomain", "host_prefix"]),
    target=st.integers(0, len(OUTLETS) * PER_OUTLET - 1),
    section=st.integers(0, len(SECTIONS) - 1),
    effect=st.sampled_from([REMOVE, AI_OFF, BLURB_OFF]),
    after_sweep=st.booleans(),
)
MIXED = [
    Supp("host_prefix", 0, 0, REMOVE, False),  # north/city, not /city-hall, not news.north
    Supp("subdomain", 1, 0, AI_OFF, False),
    Supp("host", 2, 0, REMOVE, True),  # east and news.east, after the sweep
    Supp("document", 7, 0, BLURB_OFF, True),
    Supp("url_key", 9, 0, REMOVE, True),
]


@pytest.fixture
def w(db: Database, tmp_path: Path) -> MonitorWorld:
    run(record_opt_out(db.dsn))
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        seed_space_sync(conn)
        conn.execute(  # the display switch on (it ships off), so a blurb the suppression did not stop would show
            "INSERT INTO policy_config (key, value, changed_by) VALUES ('display_publisher_description', 'true', "
            "'test'), ('blurb_cap_chars', '200', 'test') ON CONFLICT (key) DO UPDATE SET value = excluded.value"
        )
    return monitor_world(db, quotas=quotas_with(tmp_path, rate_minute=6000))  # every example polls


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    with Receiver([HOST]) as running:
        yield running


def _apply(db: Database, requests: list[Suppression]) -> None:
    async def body() -> None:
        async with await connect(as_api(db.dsn)) as conn:
            for request in requests:
                await apply_suppression(conn, request)

    run(body())


def _key(domain: str, i: int) -> str:
    host = domain if i % 4 else f"news.{domain}"
    return f"{host}{SECTIONS[i % 3]}/story-{i}"


def _poll_all(w: MonitorWorld, monitor: UUID) -> list[dict[str, Any]]:
    path = f"/v1/monitors/{format_id(IdPrefix.MONITOR, monitor)}/matches"
    nodes: list[dict[str, Any]] = []
    params: dict[str, Any] = {"first": 4}
    while True:
        response = w.call("GET", path, params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        nodes += [e["node"] for e in page["edges"]]
        if not page["page_info"]["has_next_page"]:
            return nodes
        params = {"first": 4, "after": page["page_info"]["end_cursor"]}


@settings(max_examples=20, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.function_scoped_fixture])  # fmt: skip
@given(supps=st.lists(SUPPS, max_size=4))
@example(supps=[])
@example(supps=MIXED)
def test_no_suppressed_document_is_matched_or_served(w: MonitorWorld, receiver: Receiver, supps: list[Supp]) -> None:
    n = next(_EXAMPLES)
    word = f"kestrel{n}"
    domains = [f"{name}-{n}.example" for name in OUTLETS]
    ids: list[UUID] = []
    keys: list[str] = []
    with psycopg.connect(w.db.dsn, autocommit=True) as conn:
        now = db_now(w.db)
        monitor = plant_monitor(conn, w.account, word, retrieval="lexical")
        webhook_monitor(conn, w.account, word, hook(receiver, f"/example-{n}"))
        for domain in domains:
            docs = [Doc(f"Ferry {word} schedule {i}", now - timedelta(hours=i + 1), BODY,
                        description=f"A short note on the ferry schedule, number {i}.", url_key=_key(domain, i))
                    for i in range(PER_OUTLET)]  # fmt: skip
            ids += publish_now(conn, outlet(conn, domain), docs)
            keys += [d.url_key or "" for d in docs]
    before = [s for s in supps if not s.after_sweep]
    later = [s for s in supps if s.after_sweep]
    _apply(w.db, [Suppression(s.scope(ids, keys, domains), s.effect, SuppressionBasis.POLICY, "test") for s in before])
    sweep_and_outbox(w.db)
    _apply(w.db, [Suppression(s.scope(ids, keys, domains), s.effect, SuppressionBasis.POLICY, "test") for s in later])

    def removed(by: list[Supp]) -> set[UUID]:
        return {ids[i] for i in range(len(ids)) if any(s.covers(i, keys, domains) for s in by if s.effect is REMOVE)}

    with psycopg.connect(w.db.dsn, autocommit=True) as conn:
        matched = {row[0] for row in matches(conn, monitor)}
    assert matched == set(ids) - removed(before), "the sweep matched a removed document, or missed a listable one"
    nodes = _poll_all(w, monitor)
    served = [UUID(node["document"]["document_id"].removeprefix("doc_")) for node in nodes]
    assert len(served) == len(set(served))
    assert set(served) == matched - removed(supps), "EP-13 served a removed match, or hid a listable one"
    slots = runner(w.db, loopback_client(receiver))
    while (outcome := run(slots.deliver_one())) is not None:
        assert outcome in {"succeeded", "cancelled"}, outcome  # cancelled: every match of the row was removed
    sent = [m["document"] for x in receiver.received() if x.path == f"/example-{n}" for m in x.json["matches"]]
    delivered = [UUID(card["document_id"].removeprefix("doc_")) for card in sent]
    assert len(delivered) == len(set(delivered))
    assert set(delivered) == set(served), "a delivery carried a removed match, or left out a listable one"
    index = {d: i for i, d in enumerate(ids)}
    for card in [node["document"] for node in nodes] + sent:
        i = index[UUID(card["document_id"].removeprefix("doc_"))]
        covering = {s.effect for s in supps if s.covers(i, keys, domains)}
        if AI_OFF in covering:
            assert card["rights"]["ai_input"] == "deny" and card["summary"] is None, keys[i]
        else:
            assert card["rights"]["ai_input"] == "allow", keys[i]
        if BLURB_OFF in covering:
            assert card["publisher_blurb"] is None, keys[i]
        else:
            assert card["publisher_blurb"], keys[i]  # the switch is on: the check above is not vacuous
    if not supps:
        assert len(served) == len(ids)
