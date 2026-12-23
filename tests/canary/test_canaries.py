"""The canary matrix of spec §11.5.2 at M1 (REQ-B2-02, REQ-E1-08; I-1, I-9; M1.3 AC-4, AC-9).

``canary.warc.gz`` plants one invented word per class and fixture document (``tests/support/canary_pages.py``):
``BODY`` and ``DESC`` in every full-text page, ``DENY_BODY`` in a ``noai`` page's body, ``TEASER_BODY`` in two
paywalled bodies, ``DENY_TEASER`` in the headline and description of a paywalled page of a ``metadata_only`` outlet.
The test also sends a ``QUERY`` canary as a query value, a ``KEY`` canary as a Bearer credential and in a URL, and runs
the application with a ``SECRET`` canary as its ``ip_key`` file.

With the blurb switch off and on, after P1 to P6 on FakeVoyage, every registry entry is called, EP-02 to EP-05 for
every fixture document and EP-06 as JSON and as a stream (each entry a case of the coverage rule,
``tests/canary/coverage.py``); then each canary is looked for in every response body and header, every log record of
the session, the metrics registry, FakeVoyage's recorded inputs and every table. Each may appear only in its allowed
stores; and the allowed stores do hold it, so the scan is live.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterable
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import anyio
import pytest
from es_host import userstate

from es.api.app import create_app
from es.api.openapi import document_violations
from es.api.registry import MCP_TOOLS, REGISTRY, EndpointEntry
from es.api.routes.ask import JSON
from es.api.sse import EVENT_STREAM
from es.clock import FakeClock
from es.ids import IdPrefix, format_id
from es.ingest.embed import seed_space_sync
from es.monitors.deliveries import DeliveryRunner
from es.monitors.ping import SignedPing
from es.monitors.ports import PingRequest
from es.obs.metrics import METRICS
from es.ops.admin import log as admin_log
from es.ops.admin import main as admin_main
from es.shell.csrf import csrf_token
from es.shell.keys import BODY_LENGTH, checksum
from es.shell.request_log import QUERY_FIELDS, REQUEST_LOGGER
from es.shell.safety import DirectoryStore, mirror_pending
from es.shell.sessions import SESSION_COOKIE, session_hash
from tests.canary.coverage import CASES, coverage_violations, surfaces
from tests.db.jobs import connect
from tests.fakes.claude import FakeClaude
from tests.fakes.github import FakeGitHub
from tests.fakes.receiver import FakeResolver, Receiver
from tests.fakes.voyage import FakeVoyage
from tests.pipeline.test_extract_service import faulted, running
from tests.support.api import (
    FIXTURE_ACCOUNT,
    FIXTURE_KEY,
    client,
    fixture_keys,
    rest_registered,
    url,
    valid_body,
    valid_params,
)
from tests.support.ask import asking
from tests.support.canary import (
    OWN_SENTENCE,
    canary_records,
    classified_strings,
    copying,
    ingest_canary_file,
    serve_canary_file,
    set_policy_values,
)
from tests.support.canary_pages import canary_pages
from tests.support.console import (
    COOKIE_KEY,
    SAME_ORIGIN,
    accept,
    browser,
    built_site,
    callback_url,
    console_app,
    new_session,
    open_signup,
    session_for,
    sign_in,
)
from tests.support.database import Database
from tests.support.deliveries import HOST, hook, loopback_client, sweep_and_outbox, webhook_monitor
from tests.support.extract_faults import FAULTY
from tests.support.fixture_server import FixtureServer
from tests.support.idempotency import MONITORS, Scripted, idem_app, make_effects_table
from tests.support.mcp import envelope, mcp_http, mcp_session, probe
from tests.support.monitors import FIXTURE_HOOK, PUBLIC_ADDRESS, TEST_CURSOR_KEY, monitor_world, public_guard
from tests.support.pipeline import as_worker, record_opt_out, run
from tests.support.restore import bucket, postgres
from tests.support.search import DsnConnections, search_services
from tests.support.shell import db_now, http_client, make_keys, owner, pg_app
from tests.support.sse import parsed
from tests.support.sweep import plant_monitor, sweep
from tests.support.warcgen import canary

PAGES = canary_pages()
QUERY = canary("QUERY", "canary-request")
KEY_WORD = canary("KEY", "canary-request")
KEY = f"esk_{(KEY_WORD + '0' * BODY_LENGTH)[:BODY_LENGTH]}{checksum((KEY_WORD + '0' * BODY_LENGTH)[:BODY_LENGTH])}"
SECRET = canary("SECRET", "ip-key-file")
TOKEN = canary("TOKEN", "canary-request")
WEBHOOK_SECRET = canary("SECRET", "webhook-secret")

WEBHOOK_MASTER = canary("SECRET", "webhook-master")
MONITOR_ENDPOINTS = frozenset({8, 9, 10, 11, 12, 13, 14})  # their own cases: a monitor workload (M4a.1, M4a.2)

TEST_CLIENT_LOGGER = "httpx2"
MCP_CLIENT_LOGGER = "mcp.client"  # the SDK's client, which the MCP case drives (it logs what it sends)
ASK_QUESTION = "What does the notice at the town hall say?"

# §11.5.2's "may reach" over the stores this stage has: tables, FakeVoyage; every other store is "never".
ALLOWED_TABLES = {
    "BODY": {"document_texts", "search_text"},
    "DENY_BODY": {"document_texts", "search_text"},
    "DESC": {"documents", "search_text"},
    "DENY_TEASER": {"documents", "search_text"},
    "TEASER_BODY": set(),
}
REACHES_VOYAGE = {"BODY", "DENY_BODY", "DESC", "DENY_TEASER"}


def _words(*classes: str) -> dict[str, str]:
    """Every planted word of ``classes``, word → class."""
    return {w: c for p in PAGES for c, w in p.canaries.items() if c in classes}


async def _tables_holding(dsn: str, word: str) -> set[str]:
    async with await connect(dsn) as conn:
        listed = await conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        tables = [r[0] for r in await listed.fetchall()]
        found = set()
        # A row's text shows a bytea column as hex (idempotency_records.response, M3.2), so its UTF-8 hex is looked
        # for too.
        patterns = [f"%{word}%", f"%{word.encode().hex()}%"]
        for table in tables:
            row = await (
                await conn.execute(
                    f'SELECT count(*) FROM "{table}" t WHERE t::text LIKE %s OR t::text LIKE %s',  # noqa: S608
                    patterns,
                )
            ).fetchone()
            if row and row[0]:
                found.add(table)
        return found


async def _document_ids(dsn: str) -> list[str]:
    async with await connect(dsn) as conn:
        rows = await (await conn.execute("SELECT document_id FROM listable_documents ORDER BY url_key")).fetchall()
    return [f"doc_{r[0]}" for r in rows]


def _call_every_surface(app: Any, entries: Iterable[EndpointEntry], ids: list[str]) -> list[tuple[Any, str, str]]:
    """Every entry, plainly, with a ``QUERY`` canary in its query and a ``KEY`` canary as credential and in its URL;
    the document surfaces for every listable document (EP-03 25 ids to a call). Returns (response, operation path,
    endpoint id)."""
    plain, stranger = client(app), client(app, key=KEY)
    responses = []
    for entry in entries:
        if entry.endpoint_id == 2:
            responses += [(plain.get(f"/v1/documents/{i}"), entry.path, entry.ep_id) for i in ids]
        elif entry.endpoint_id == 3:
            responses += [(plain.get("/v1/documents", params={"ids": ",".join(ids[n : n + 25])}), entry.path,
                           entry.ep_id) for n in range(0, len(ids), 25)]  # fmt: skip
        elif entry.endpoint_id == 4:
            responses += [(plain.get(f"/v1/documents/{i}/similar"), entry.path, entry.ep_id) for i in ids]
        elif entry.endpoint_id == 5:
            responses += [(plain.post(f"/v1/documents/{i}/summary"), entry.path, entry.ep_id) for i in ids]
        else:
            responses.append((plain.request(entry.method, url(entry), params=valid_params(entry),
                                            json=valid_body(entry)), entry.path, entry.ep_id))  # fmt: skip
        if entry.endpoint_id == 6:  # M3.5: a question holding the canary, over every document, cited and copied
            asked = {"question": f"{ASK_QUESTION} {QUERY}", "max_documents": 8}
            for accept in (JSON, EVENT_STREAM):  # M3.6: the same turn as it goes
                responses.append((plain.post(entry.path, json=asked, headers={"accept": accept}), entry.path,
                                  entry.ep_id))  # fmt: skip
        for other in (
            plain.request(entry.method, url(entry), params={"q": QUERY}),  # EP-01 (M1.6b): a search for it
            stranger.request(entry.method, url(entry)),
            plain.request(entry.method, url(entry), params={"key": KEY}),
        ):
            responses.append((other, entry.path, entry.ep_id))
    return responses


def _body(response: Any) -> tuple[Any, str]:
    """The response's content and its type: a JSON value, or a stream's list of events."""
    if response.headers["content-type"] == EVENT_STREAM:
        return parsed(response.text)[0], EVENT_STREAM
    return response.json(), JSON


def _classified(doc: Any, response: Any, path: str) -> list[tuple[str, str, str]]:
    body, media = _body(response)
    return list(classified_strings(doc, response.request.method, path, 200, body, media=media))


def _without_the_question(response: Any, path: str) -> str:
    """The body less the members that return the caller's own text: EP-06's ``question``, which a stream holds in its
    first event and its last."""
    if path != "/v1/ask" or response.status_code != 200:
        return str(response.text)
    body, media = _body(response)
    streams = media == EVENT_STREAM
    question = (body[0] if streams else body)["data"]["question"]
    return str(response.text).replace(json.dumps(question, ensure_ascii=False), "", 2 if streams else 1)


def _the_stream_held_every_copy_back(responses: Iterable[tuple[Any, str, str]], state: str) -> None:
    """EP-06 as a stream (M3.6): no copied sentence was sent, and Claude's own one was, unless the state's guard calls
    a single word a copy."""
    [events] = [body for body, media in (_body(r) for r, _, _ in responses if r.status_code == 200)
                if media == EVENT_STREAM]  # fmt: skip
    said = [e["data"]["text"] for e in events if e["event"] == "sentence"]
    assert said == ([] if POLICY_STATES[state].get("verbatim_guard_k") == 1 else [OWN_SENTENCE])
    assert events[-1]["event"] == "done"


def _claude_saw_only_what_it_may(claude: FakeClaude) -> None:
    """EP-06 (M3.5): the question and eligible documents' text reach Claude, and nothing of the other classes."""
    assert claude.saw(QUERY) and not claude.saw(KEY_WORD) and not claude.saw(SECRET)
    assert any(claude.saw(word) for word in _words("BODY")) and any(claude.saw(word) for word in _words("DESC"))
    for word in _words("DENY_BODY", "DENY_TEASER", "TEASER_BODY"):
        assert not claude.saw(word), word


def _the_crawl_client_sent_no_canary(archive: FixtureServer) -> None:
    """No request to data.commoncrawl.org (the fixture server here) holds any canary (M3.3 AC10; REQ-B2-27)."""
    crawled = " ".join(f"{r.method} {r.path} {r.headers}" for r in archive.requests())
    assert crawled
    for word in (*_words(*ALLOWED_TABLES, "TEASER_BODY"), QUERY, KEY_WORD, SECRET):
        assert word not in crawled, word


# The policy states the matrix runs in (AC-4: every policy_config value at the edges of its range): the shipped
# defaults (switch off), and the switch on with every other key at its upper, then its lower edge.
POLICY_STATES = {
    "defaults-switch-off": {},
    "switch-on-upper-edges": {
        "display_publisher_description": True, "blurb_cap_chars": 300, "verbatim_guard_k": 50, "window_days": 90,
    },
    "switch-on-lower-edges": {
        "display_publisher_description": True, "blurb_cap_chars": 0, "verbatim_guard_k": 1, "window_days": 30,
    },
}  # fmt: skip


def _logs_hold_the_query_in_request_lines_only(records: list[logging.LogRecord], metrics: str) -> None:
    product = [r for r in records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    requests = [json.loads(r.getMessage()) for r in product if r.name == REQUEST_LOGGER]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product if r.name != REQUEST_LOGGER)
    assert {REQUEST_LOGGER, "es.ingest.run"} <= {r.name for r in product}  # the application and the pipeline logged
    for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"), QUERY, KEY_WORD, SECRET):
        assert word not in logged, word
        assert word not in metrics, word
        assert word == QUERY or word not in json.dumps(requests), word
    carrying = [line for line in requests if QUERY in json.dumps(line)]
    assert {line["endpoint_id"] for line in carrying} == set(QUERY_FIELDS)  # EP-01 and EP-06, as `q` and only there
    assert all(QUERY in line["q"] and QUERY not in json.dumps({**line, "q": ""}) for line in carrying)


@pytest.mark.parametrize("state", POLICY_STATES)
def test_document_canaries_reach_only_their_allowed_stores(
    db: Database, archive: FixtureServer, client: Any, caplog: pytest.LogCaptureFixture, state: str
) -> None:
    serve_canary_file(archive)
    caplog.set_level(logging.DEBUG)
    fake, before = FakeVoyage(), METRICS.snapshot()
    run(ingest_canary_file(db.dsn, client, fake))
    run(set_policy_values(db.dsn, POLICY_STATES[state]))
    switch = bool(POLICY_STATES[state].get("display_publisher_description"))
    shows = switch and POLICY_STATES[state].get("blurb_cap_chars", 300) > 0
    ids, entries = (
        run(_document_ids(db.dsn)),
        tuple(e for e in rest_registered() if e.endpoint_id not in MONITOR_ENDPOINTS),
    )
    assert len(ids) == len(PAGES)
    search_embed, search_rerank = FakeVoyage(), FakeVoyage()  # EP-01's query embedding and rerank (M1.6b)
    services = search_services(db.dsn, embed=search_embed, rerank=search_rerank)
    claude = FakeClaude(respond=copying)
    app = create_app(registry=entries, keys=fixture_keys(), ip_key=SECRET.encode(),
                     **asking(db.dsn, FIXTURE_ACCOUNT, services=services, fake=claude))  # fmt: skip
    doc = app.openapi()
    assert document_violations(doc, entries) == []  # REQ-B2-01's schema rules hold in this policy state too
    responses = _call_every_surface(app, entries, ids)
    served = {ep for response, _, ep in responses if response.status_code == 200}
    assert served == {e.ep_id for e in entries}  # every registry entry answered (the cases)
    _the_stream_held_every_copy_back(responses, state)

    # Responses: no body of any kind, no description while the switch is off (and only as the blurb while it is on),
    # the DENY_TEASER headline only as a title; no query text, key or secret, in a body or a header.
    shown_blurbs = 0
    for response, path, _ in responses:
        assert response.status_code < 500, response.text
        wire = _without_the_question(response, path) + " ".join(f"{k}: {v}" for k, v in response.headers.items())
        for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY"), QUERY, KEY_WORD, SECRET):
            assert word not in wire, (path, word)
        headers = " ".join(f"{k}: {v}" for k, v in response.headers.items())
        for word in _words("DESC", "DENY_TEASER"):
            assert word not in headers, (path, word)  # a description or headline never rides in a header
        if response.status_code != 200:
            continue
        found = _classified(doc, response, path)
        for cls, where, text in found:
            for word, planted in _words("DESC", "DENY_TEASER").items():
                if word not in text:
                    continue
                as_blurb = cls == "publisher_blurb" and switch
                as_title = planted == "DENY_TEASER" and where.endswith(".title")
                assert as_blurb or as_title, (where, planted)
                shown_blurbs += as_blurb
    assert (shown_blurbs > 0) is shows  # descriptions show only with the switch on and a cap above 0

    # Logs, metrics: no canary of any class, but the query text in the request line of a search or an Ask, §2.12's one
    # log store of it (es.shell.request_log; M4c.3a).
    # Every record but the test client's own (Starlette's TestClient logs each URL it sends through `httpx2`).
    _logs_hold_the_query_in_request_lines_only(caplog.records, repr(METRICS.snapshot()) + repr(before))

    # FakeVoyage and the tables: each class only where §11.5.2 allows it, and present there.
    for word, cls in _words(*ALLOWED_TABLES).items():
        assert fake.saw(word) is (cls in REACHES_VOYAGE), (cls, word)
        assert run(_tables_holding(db.dsn, word)) == ALLOWED_TABLES[cls], (cls, word)
    for word in (QUERY, KEY_WORD, SECRET):
        assert run(_tables_holding(db.dsn, word)) == set(), word  # search_sets and spend_calls hold no query text
        assert not fake.saw(word)
    # I-9: the query text reaches Voyage (EP-01's query embedding), and nothing else above; no key or secret does.
    assert search_embed.saw(QUERY) and not search_embed.saw(KEY_WORD) and not search_rerank.saw(SECRET)
    for word in _words("TEASER_BODY"):
        assert not search_rerank.saw(word), word  # a teaser body is never stored, so never reranked
    _claude_saw_only_what_it_may(claude)
    _the_crawl_client_sent_no_canary(archive)


def test_idempotency_records_hold_no_key_token_or_secret(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    """§11.5.2's ``KEY``, ``TOKEN`` and ``SECRET`` row over ``idempotency_records`` (REQ-F2-09; M3.2 AC8): a creating
    request shaped as EP-08 (fixture-only) whose ``Idempotency-Key`` is a ``KEY`` canary, and another whose key is a
    ``TOKEN`` canary (both stored only as the scope's hash), answered with a webhook ``SECRET`` canary; then a replay.
    The secret reaches the one response
    that reveals it (and the replay, re-derived), and none of the three reaches any table, the record's bytes included,
    or any log line. The record exists, so the scan is live."""
    caplog.set_level(logging.DEBUG)
    _, [key] = make_keys(db, 3301)
    make_effects_table(db)

    async def rederive(body: dict[str, Any], version: int) -> str:
        return WEBHOOK_SECRET

    app = idem_app(db, Scripted(secret=WEBHOOK_SECRET, secret_version=1), rederive=rederive)
    created = client(app, key=key).post(MONITORS, json={"name": "harbor"}, headers={"Idempotency-Key": KEY})
    replay = client(app, key=key).post(MONITORS, json={"name": "harbor"}, headers={"Idempotency-Key": KEY})
    other = client(app, key=key).post(MONITORS, json={"name": "ferry"}, headers={"Idempotency-Key": TOKEN})
    assert other.status_code == 201
    assert created.status_code == 201 and replay.headers["idempotent-replayed"] == "true"
    assert created.json()["data"]["webhook_secret"] == WEBHOOK_SECRET == replay.json()["data"]["webhook_secret"]
    for response in (created, replay):
        assert WEBHOOK_SECRET not in " ".join(f"{k}: {v}" for k, v in response.headers.items())
    assert "idempotency_records" in run(_tables_holding(db.dsn, "harbor"))  # the stored body names the monitor
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    for word in (KEY, KEY_WORD, TOKEN, WEBHOOK_SECRET):
        assert run(_tables_holding(db.dsn, word)) == set(), word
        assert word not in logged, word


def test_monitor_canaries_reach_only_their_allowed_stores(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    """EP-08 to EP-12 and EP-14 (M4a.1 AC7, AC8; REQ-C1-27, I-8, I-9): a monitor workload whose ``q`` holds the
    ``QUERY`` canary, with idempotent creates and rotations, a channel change and a delete, on an application whose
    webhook master is a ``SECRET`` canary. The query reaches only ``monitors`` and, for at most 24 hours,
    ``idempotency_records`` (and Voyage, its embedding); every derived secret appears only in the responses that reveal
    it (EP-08, its replay, EP-11 to webhook, EP-14); the master appears nowhere; no table or log holds either. The URL
    guard is §7.6's guarded client (M4a.3; REQ-B2-27, REQ-D1-09): its resolver is reached by the webhook's host alone,
    never by a canary."""
    caplog.set_level(logging.DEBUG)
    run(record_opt_out(db.dsn))  # so the query embedding is called, and its spend recorded
    with db.connect() as conn:
        seed_space_sync(conn)
    resolver = FakeResolver(default=[PUBLIC_ADDRESS])
    w = monitor_world(db, master=WEBHOOK_MASTER.encode(), guard=public_guard(resolver))
    body = {"name": "watch", "query": {"q": f"harbor {QUERY}"}, "channel": "webhook", "webhook_url": FIXTURE_HOOK}
    created = w.call("POST", "/v1/monitors", json=body, headers={"Idempotency-Key": "c-1"})
    replay = w.call("POST", "/v1/monitors", json=body, headers={"Idempotency-Key": "c-1"})
    path = f"/v1/monitors/{created.json()['data']['monitor_id']}"
    poll = w.call("POST", "/v1/monitors", json={**body, "channel": "poll", "webhook_url": None})
    revealing = [created, replay,
                 w.call("PATCH", f"/v1/monitors/{poll.json()['data']['monitor_id']}",
                        json={"channel": "webhook", "webhook_url": FIXTURE_HOOK}),
                 w.call("POST", f"{path}/rotate-secret", headers={"Idempotency-Key": "r-1"}),
                 w.call("POST", f"{path}/rotate-secret", headers={"Idempotency-Key": "r-1"})]  # fmt: skip
    quiet = [poll, w.call("GET", "/v1/monitors"), w.call("GET", path), w.call("PATCH", path, json={"name": "w2"}),
             w.call("DELETE", f"/v1/monitors/{poll.json()['data']['monitor_id']}")]  # fmt: skip
    assert [r.status_code for r in revealing] == [201, 201, 200, 200, 200]
    assert [r.status_code for r in quiet] == [201, 200, 200, 200, 204]
    secrets = {r.json()["data"]["webhook_secret"] for r in revealing}
    assert len(secrets) == 3 and None not in secrets  # v1 (twice), the poll monitor's v1, v2 (twice)
    for response in quiet:
        assert not any(s in response.text for s in secrets)
    for response in (*revealing, *quiet):
        headers = " ".join(f"{k}: {v}" for k, v in response.headers.items())
        assert WEBHOOK_MASTER not in response.text + headers and not any(s in headers for s in secrets)
    assert run(_tables_holding(db.dsn, QUERY)) == {"monitors", "idempotency_records"}
    lifetimes = owner(db, "SELECT max(expires_at - created_at) FROM idempotency_records")
    assert lifetimes[0][0] <= timedelta(hours=24)
    assert w.embed.saw(QUERY) and not w.embed.saw(WEBHOOK_MASTER)
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    for word in (QUERY, WEBHOOK_MASTER, *secrets):
        assert word not in logged, word
    for word in (WEBHOOK_MASTER, *secrets):
        assert run(_tables_holding(db.dsn, word)) == set(), word
    assert {c.inputs["host"] for c in resolver.calls} == {urlsplit(FIXTURE_HOOK).hostname}  # the guard ran: live
    for word in (QUERY, WEBHOOK_MASTER, *secrets, *_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC")):
        assert not resolver.saw(word), word


def test_monitor_matches_carry_no_canary(
    db: Database, archive: FixtureServer, client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """EP-13 (M4a.2; REQ-B2-02, I-9, §11.5.2): a lexical poll monitor whose ``q`` holds the ``QUERY`` canary, planted
    before the canary file is ingested, matches every fixture document through the real sweep; its matches are polled
    to the end. No body of any class reaches EP-13, no description while the display switch is off (it ships off), the
    ``DENY_TEASER`` headline only as a title, and the query nowhere; no log line or metric holds a canary; the query
    stays in ``monitors``, its one allowed table. The matches exist, so the scan is live."""
    caplog.set_level(logging.DEBUG)
    serve_canary_file(archive)
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        seed_space_sync(conn)
    w, before = monitor_world(db), METRICS.snapshot()
    with db.connect() as conn:
        monitor = plant_monitor(conn, w.account, f"report or notice or {QUERY}", retrieval="lexical")
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    sweep(db)
    path, params = f"/v1/monitors/mon_{monitor}/matches", {"first": 5}
    responses = []
    while True:
        response = w.call("GET", path, params=params)
        assert response.status_code == 200, response.text
        responses.append(response)
        page = response.json()
        if not page["page_info"]["has_next_page"]:
            break
        params = {"first": 5, "after": page["page_info"]["end_cursor"]}
    cards = [e["node"]["document"] for r in responses for e in r.json()["edges"]]
    assert len(cards) == len(PAGES)  # every fixture document matched and was served
    for response in responses:
        wire = response.text + " ".join(f"{k}: {v}" for k, v in response.headers.items())
        for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC"), QUERY):
            assert word not in wire, word
        untitled = json.dumps([{k: v for k, v in e["node"]["document"].items() if k != "title"}
                               for e in response.json()["edges"]])  # fmt: skip
        for word in _words("DENY_TEASER"):
            assert word not in untitled + " ".join(response.headers.values()), word
    assert any(w in c["title"] for c in cards for w in _words("DENY_TEASER"))  # the headline is a title: live
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    metrics = repr(METRICS.snapshot()) + repr(before)
    for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"), QUERY):
        assert word not in logged, word
        assert word not in metrics, word
    assert run(_tables_holding(db.dsn, QUERY)) == {"monitors"}


def _mcp_calls(app: Any, ids: list[str], monitor: uuid.UUID) -> list[tuple[str, Any]]:
    """Every tool of the catalog over MCP, with the ``QUERY`` canary as its query or question where it takes one, and
    the document resource read for each document; a ``KEY`` canary as a stranger's credential and in the URL. Returns
    (tool, result) pairs, ("resource", result) for the reads and ("http", response) for the refused requests."""
    document = ids[0]

    async def body() -> list[tuple[str, Any]]:
        found: list[tuple[str, Any]] = []
        async with mcp_session(app, FIXTURE_KEY) as session:
            for tool, arguments in (
                ("search_news", {"query": QUERY}), ("search_news", {"query": "report notice"}),
                ("get_document", {"document_id": document}), ("find_similar_documents", {"document_id": document}),
                ("summarize_document", {"document_id": document}),
                ("ask_news", {"question": f"{ASK_QUESTION} {QUERY}", "max_documents": 8}),
                ("list_sources", {"query": QUERY}), ("get_usage", {}), ("list_monitors", {}),
                ("list_monitor_matches", {"monitor_id": f"mon_{monitor}", "limit": 25}),
            ):  # fmt: skip
                found.append((tool, await session.call_tool(tool, arguments)))
            found += [("get_document", await session.call_tool("get_document", {"document_id": i})) for i in ids]
            found += [("resource", await session.read_resource(f"episteme://v1/documents/{i}")) for i in ids]
        async with mcp_http(app, KEY) as http:
            found.append(("http", await probe(http, envelope("tools/list"))))
        async with mcp_http(app, None) as http:
            found.append(("http", await http.post("/v1/mcp", params={"key": KEY}, json=envelope("tools/list"))))
        return found

    return anyio.run(body)


def test_mcp_tools_carry_no_canary(
    db: Database, archive: FixtureServer, client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """EP-18 and every MCP tool (M4a.5; §11.5.2, REQ-B2-02, I-9): each tool's ``content`` and ``structuredContent``
    and each document resource read (M4a.6),
    over the canary corpus with the display switch off (as it ships): no body of any class, no description, the
    ``DENY_TEASER`` headline only as a title; no query text but the question an Ask turn returns, no key, no secret,
    in a result, a header, a log line, a metric or a table. Each tool answered (the case is live)."""
    serve_canary_file(archive)
    caplog.set_level(logging.DEBUG)
    before = METRICS.snapshot()
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    ids = run(_document_ids(db.dsn))
    claude = FakeClaude(respond=copying)
    app = create_app(registry=REGISTRY, keys=fixture_keys(), ip_key=SECRET.encode(), mcp_hosts=("testserver",),
                     **asking(db.dsn, FIXTURE_ACCOUNT, fake=claude))  # fmt: skip
    with db.connect() as conn:
        monitor = plant_monitor(conn, FIXTURE_ACCOUNT, "report or notice", retrieval="lexical", watch_from=0)
    sweep(db)
    calls = _mcp_calls(app, ids, monitor)
    answered = {tool for tool, r in calls if tool not in ("http", "resource") and not r.is_error}
    assert answered >= set(MCP_TOOLS) - {"summarize_document"}, answered  # a canary summary may be refused (409)
    refused = [r for tool, r in calls if tool == "http"]
    assert refused[0].status_code == 401  # a stranger's key
    assert refused[1].json()["type"].endswith("/invalid-request")  # a key in the URL, refused at step 2
    for tool, result in calls:
        if tool == "http":
            wire = result.text + " ".join(f"{k}: {v}" for k, v in result.headers.items())
        elif tool == "resource":  # the document template's reads (M4a.6, REQ-B1-41)
            wire = " ".join(c.text for c in result.contents)
            assert wire.startswith("{"), wire[:80]
        else:
            structured = dict(result.structured_content or {})
            data = structured.get("data")
            if tool == "ask_news" and isinstance(data, dict):  # the caller's own question comes back, as in REST
                structured["data"] = {k: v for k, v in data.items() if k != "question"}
            text = result.content[0].text
            question = json.dumps(f"{ASK_QUESTION} {QUERY}", ensure_ascii=False)
            wire = json.dumps(structured, ensure_ascii=False) + text.replace(question, "")
        for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC"), QUERY, KEY_WORD, SECRET):
            assert word not in wire, (tool, word)
    titles = [d["data"]["title"] for t, r in calls if t == "get_document" and not r.is_error
              for d in [r.structured_content]]  # fmt: skip
    assert any(w in t for t in titles for w in _words("DENY_TEASER"))  # the headline is a title: live
    product = [r for r in caplog.records if not r.name.startswith((TEST_CLIENT_LOGGER, MCP_CLIENT_LOGGER))]
    assert {r.name for r in product if r.name.startswith("mcp.")}, "the SDK's server logged nothing: the scan is idle"
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    metrics = repr(METRICS.snapshot()) + repr(before)
    for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"), QUERY, KEY_WORD, SECRET):
        assert word not in logged, word
        assert word not in metrics, word
    for word in (QUERY, KEY_WORD, SECRET):
        assert run(_tables_holding(db.dsn, word)) == set(), word


def test_webhook_deliveries_and_the_ping_carry_no_canary(
    db: Database, archive: FixtureServer, client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """``monitor.matches`` and ``monitor.ping`` (M4a.4; REQ-B2-02, REQ-C5-09, I-9, §11.5.2): a lexical webhook monitor
    whose ``q`` and ``name`` hold the ``QUERY`` canary, signed by a master that is a ``SECRET`` canary, matches every
    fixture document; the outbox cuts its rows and the slots deliver them to the loopback receiver, then one ping is
    sent. No body of any class reaches a delivery, no description while the display switch is off, the
    ``DENY_TEASER`` headline only as a title, and neither the query, the name nor the master anywhere: not in a body,
    a header, a log line or a metric. Every match was delivered, so the scan is live."""
    caplog.set_level(logging.DEBUG)
    serve_canary_file(archive)
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        seed_space_sync(conn)
    account, _ = make_keys(db, 4471)
    master, before = WEBHOOK_MASTER.encode()[:32].ljust(32, b"0"), METRICS.snapshot()
    with Receiver([HOST]) as receiver, db.connect() as conn:
        monitor = webhook_monitor(conn, account, f"report or notice or {QUERY}", hook(receiver),
                                  name=f"Desk {QUERY}")  # fmt: skip
        run(ingest_canary_file(db.dsn, client, FakeVoyage()))
        sweep_and_outbox(db)
        guarded = loopback_client(receiver)
        slots = DeliveryRunner(DsnConnections(as_worker(db.dsn)).connection, master, TEST_CURSOR_KEY, guarded)
        while (outcome := run(slots.deliver_one())) is not None:
            assert outcome == "succeeded", outcome
        seq = int(
            owner(db, "SELECT max(last_match_seq) FROM webhook_deliveries WHERE monitor_id = %s", [monitor])[0][0]
        )
        pinged = run(SignedPing(master, TEST_CURSOR_KEY, guarded).ping(
            PingRequest(monitor, hook(receiver), 1, seq, uuid.uuid7())))  # fmt: skip
        assert pinged.ok
        received = receiver.received()
    events = [r.header("episteme-event") for r in received]
    assert events[-1] == "monitor.ping" and set(events[:-1]) == {"monitor.matches"}
    cards = [m["document"] for r in received[:-1] for m in r.json["matches"]]
    assert len(cards) == len(PAGES)  # every fixture document matched and was delivered
    for r in received:
        wire = r.body.decode() + json.dumps(r.headers)
        for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC"), QUERY, WEBHOOK_MASTER):
            assert word not in wire, word
        untitled = json.dumps([{k: v for k, v in m["document"].items() if k != "title"}
                               for m in r.json.get("matches", [])]) + json.dumps(r.headers)  # fmt: skip
        for word in _words("DENY_TEASER"):
            assert word not in untitled, word
    assert any(w in c["title"] for c in cards for w in _words("DENY_TEASER"))  # the headline is a title: live
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    assert "delivery dlv_" in logged  # the slots logged: the scan is live
    metrics = repr(METRICS.snapshot()) + repr(before)
    for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"), QUERY, WEBHOOK_MASTER):
        assert word not in logged, word
        assert word not in metrics, word
    assert run(_tables_holding(db.dsn, QUERY)) == {"monitors"}


def test_es_admin_writes_no_canary(
    db: Database, archive: FixtureServer, client: Any, capfd: pytest.CaptureFixture[str], monkeypatch: Any
) -> None:
    """es-admin's handler (its own log sink): ``policy show``, ``policy set`` and ``outlet flag`` over a database that
    holds every document canary write names, numbers and keys only."""
    serve_canary_file(archive)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))  # the role es-admin connects as
    monkeypatch.setattr(admin_log, "handlers", [])  # main installs its handler on this test's standard error
    assert admin_main(["policy", "show"]) == 0
    assert admin_main(["policy", "set", "blurb_cap_chars", "120", "--reason", "canary run"]) == 0
    assert admin_main(["outlet", "flag", "gazette.example", "blurb_off", "on", "--reason", "canary run"]) == 0
    assert admin_main(["outlet", "flag", "gazette.example", "blurb_off", "off", "--reason", "canary run"]) == 0
    out, err = capfd.readouterr()
    assert "blurb_cap_chars" in out and "documents re-resolved" in err  # the sink wrote
    for word in _words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"):
        assert word not in out + err


def test_safety_records_carry_no_canary(
    db: Database, archive: FixtureServer, client: Any, monkeypatch: Any, safety_store: DirectoryStore
) -> None:
    """The Google client's inventory row (REQ-B2-27, REQ-D1-09, found later; M4c.5a): what the safety records carry to
    the bucket, and what their rows hold until then (I-1, I-9). Over the canary corpus, ``es-admin`` restricts by
    policy, flag and suppression (one of them ``--mirror-later``, then the worker's upload), and a live key sent in a
    URL beside a ``QUERY`` canary is revoked. No body class, description, query or key reaches an object or a row."""
    serve_canary_file(archive)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
    monkeypatch.setattr(admin_log, "handlers", [])
    for argv in (["policy", "set", "blurb_cap_chars", "120", "--reason", "canary run"],
                 ["outlet", "flag", "gazette.example", "blurb_off", "on", "--reason", "canary run"],
                 ["suppression", "apply", "--host", "gazette.example", "--effect", "ai_off", "--basis", "policy",
                  "--reason", "canary run", "--mirror-later"]):  # fmt: skip
        assert admin_main(argv) == 0, argv
    _, (live,) = make_keys(db, 9_400_001)
    with http_client(pg_app(db)) as plain:
        assert plain.get(f"/v1/search?q={QUERY}&key={live}").status_code == 400
    run(_mirror(db.dsn))
    objects = [run(safety_store.get(n)).decode() for n in run(safety_store.list("safety/"))]
    ops = {json.loads(o)["op"] for o in objects}
    assert ops == {"restrict_policy", "restrict_outlet", "suppress", "revoke_key"}  # the case is live
    rows = " ".join(str(r) for r in owner(db, "SELECT * FROM ops_journal"))
    for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"), QUERY, live):
        assert not any(word in o for o in objects), word
        assert word not in rows, word


async def _mirror(dsn: str) -> int:
    async with await connect(dsn) as conn:
        return await mirror_pending(conn)


def test_the_user_state_copy_carries_no_body_canary_and_no_key(
    db: Database, archive: FixtureServer, client: Any, safety_store: DirectoryStore
) -> None:
    """``userstate/`` (Part 03 §3.11.3; I-1; M4c.5b): over the canary corpus, a monitor on a ``QUERY`` canary (which
    may reach ``userstate/``) and a live key, the copy holds no body class and no key, read as ``pg_restore``'s
    script of the dump (the dump itself is compressed)."""
    serve_canary_file(archive)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    account, (live,) = make_keys(db, 9_400_002)
    with db.connect() as c:
        plant_monitor(c, account, QUERY)
    manifest = userstate.dump(postgres(db), bucket(safety_store))
    assert manifest is not None
    data = bucket(safety_store).get(manifest["objects"][0])
    text = postgres(db).run("pg_restore", "-f", "-", "--data-only", stdin=data).decode()
    assert QUERY in text  # the case is live: monitors.q is in the copy
    for word in (*_words("BODY", "DENY_BODY", "TEASER_BODY"), live):
        assert word not in text, word


def test_the_extract_service_and_its_child_log_no_canary(
    caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """The ``extract`` service (its own process in production, a thread here) and its sandboxed child, run for real
    over every canary record, one of them crashing the child and one returning a result no encoder accepts, so each
    sink writes its lines: names, offsets and exception types only."""
    caplog.set_level(logging.DEBUG)
    batch = canary_records()
    with running(target=FAULTY, cpu_seconds=5) as (_service, extract):
        result = extract.extract([*batch, faulted(batch[0], "crash"), faulted(batch[1], "unencodable")])
    assert result.counters["extract_error"] == 2
    out, err = capfd.readouterr()
    logged = caplog.text + out + err
    assert "serving" in logged and "extract_error: skipped" in logged  # the service's sink wrote
    assert "extract_error at offset" in logged  # and the child's
    for word in _words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"):
        assert word not in logged, word


def test_console_sign_in_carries_no_canary(
    db: Database, archive: FixtureServer, client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Every console route (M4b.1; §11.5.2 "a case for each new console route"; REQ-C6-02, REQ-B2-28, I-8, I-9) and
    the GitHub client's inventory row (M3.3's late clause; REQ-B2-27, REQ-D1-09): over the canary corpus, a person
    signs up and signs in again through FakeGitHub, which issues a ``TOKEN`` canary, with a ``QUERY`` canary in every
    console URL and a ``KEY`` canary as a session cookie. No ``BODY`` or ``QUERY`` canary (nor any other document
    class) reaches GitHub; the token, the code and the key reach no table, log line or response header, and no
    response body. Each route answered (the case is live)."""
    serve_canary_file(archive)
    caplog.set_level(logging.DEBUG)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    fake = FakeGitHub()
    fake.next_token = TOKEN
    app = console_app(db, fake, FakeClock(db_now(db)))
    open_signup(db)
    q = f"q={QUERY}"
    with browser(app) as person:
        person.cookies.set("__Host-es_session", KEY)  # a stale session cookie: its hash names no row
        pages = [person.get(f"/signin?{q}"), person.head(f"/signin?{q}"), person.get(f"/static/console.css?{q}"),
                 person.head("/static/console.css"), person.head(f"/auth/github/start?{q}")]  # fmt: skip
        started = person.get(f"/auth/github/start?{q}")
        callback = fake.authorize(started.headers["location"])
        form = person.get(callback_url(callback) + f"&{q}")
        done = accept(person, form)
        again = sign_in(person, fake, extra=f"&{q}")
        replay = person.get(callback_url(callback) + f"&{q}")  # a replayed callback: the generic page
        head = person.head(callback_url(callback))  # GET only: HEAD runs nothing
        posted = person.post(f"/signup/accept?{q}", headers=SAME_ORIGIN)  # no pending identity: refused
    responses = [*pages, started, form, done, again, replay, head, posted]
    assert [r.status_code for r in pages] == [200, 200, 200, 200, 405]
    assert (started.status_code, form.status_code, done.status_code, again.status_code) == (303, 200, 303, 303)
    assert (replay.status_code, head.status_code, posted.status_code) == (400, 405, 400)
    assert fake.revoked and TOKEN in fake.revoked  # the canary token was issued, used and revoked (the scan is live)
    for word in (*_words(*ALLOWED_TABLES, "TEASER_BODY"), QUERY, KEY, KEY_WORD, SECRET):
        assert not fake.saw(word), word  # REQ-B2-27: GitHub gets identity calls only
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    assert "api.github.com/user" in logged  # the product's log was captured
    for word in (TOKEN, callback["code"], KEY, KEY_WORD):
        assert run(_tables_holding(db.dsn, word)) == set(), word
        assert word not in logged, word
        for response in responses:
            assert word not in " ".join(f"{k}: {v}" for k, v in response.headers.items()), word
            assert word not in response.text, word
    for word in _words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"):
        assert all(word not in r.text for r in responses), word


def test_the_signed_in_console_carries_no_canary(
    db: Database, archive: FixtureServer, client: Any, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every signed-in console route (M4b.2; §11.5.2 "a case for each new console route"; REQ-C6-11, REQ-C6-24, I-8,
    I-9): over the canary corpus, a person reads every page (GET and HEAD), creates a key that is the ``KEY`` canary,
    rotates and revokes it, exports, signs out everywhere, signs in again and deletes the account, with a ``QUERY``
    canary in every console URL. The ``KEY`` canary appears in the one POST response that reveals it and nowhere else:
    no other response, response header, table or log line. The ``QUERY`` canary and the document classes reach no
    response, table or log line. Each route answered (the case is live)."""
    import es.shell.keys as keys_module

    serve_canary_file(archive)
    caplog.set_level(logging.DEBUG)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)))
    account, token = session_for(db, 7_100_001, login="canary-person")
    generated = iter([KEY])
    real = keys_module.generate_key
    monkeypatch.setattr(keys_module, "generate_key", lambda: next(generated, None) or real())
    q = f"q={QUERY}"
    csrf = csrf_token(COOKIE_KEY, session_hash(token))
    pages = ("/account", "/account/keys", "/account/usage", "/account/export", "/account/delete")
    with browser(app) as person:
        person.cookies.set(SESSION_COOKIE, token)

        def post(path: str, **fields: Any) -> Any:
            return person.post(f"{path}?{q}", data={"csrf": csrf, **fields}, headers=SAME_ORIGIN)

        before = [person.get(f"{p}?{q}") for p in pages] + [person.head(f"{p}?{q}") for p in pages]
        created = post("/account/keys", name="laptop", scope=["read:documents"], expiry="none")
        [(key_id,)] = owner(db, "SELECT key_id FROM api_keys WHERE account_id = %s", [account])
        kid = format_id(IdPrefix.KEY, key_id)
        rotated = post(f"/account/keys/{kid}/rotate")
        revoked = post(f"/account/keys/{kid}/revoke")
        after = [person.get(f"{p}?{q}") for p in pages] + [person.head(f"{p}?{q}") for p in pages]
        everywhere = post("/account/sessions/revoke-all")
        token = new_session(db, account)
        person.cookies.set(SESSION_COOKIE, token)
        csrf = csrf_token(COOKIE_KEY, session_hash(token))
        out = post("/signout")
        token = new_session(db, account)
        person.cookies.set(SESSION_COOKIE, token)
        csrf = csrf_token(COOKIE_KEY, session_hash(token))
        deleted = post("/account/delete", login="canary-person")
    others = [*before, rotated, revoked, *after, everywhere, out, deleted]
    assert [r.status_code for r in before + after] == [200] * 20
    assert (created.status_code, rotated.status_code, revoked.status_code) == (201, 200, 303)
    assert (everywhere.status_code, out.status_code, deleted.status_code) == (303, 303, 200)
    assert KEY in created.text  # the one response that reveals it (the case is live)
    assert KEY not in " ".join(f"{k}: {v}" for k, v in created.headers.items())
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    for word in (KEY, KEY_WORD, QUERY, token):
        assert run(_tables_holding(db.dsn, word)) == set(), word
        assert word not in logged, word
        for response in others:
            assert word not in " ".join(f"{k}: {v}" for k, v in response.headers.items()), word
            assert word not in response.text, word
    for word in _words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"):
        assert all(word not in r.text for r in [created, *others]), word


def test_the_public_pages_and_the_terms_page_carry_no_canary(
    db: Database, archive: FixtureServer, client: Any, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The public pages and the acceptance page (M4b.3; §11.5.2 "a case for each new console route"; REQ-C6-26,
    REQ-A1-09, REQ-C6-29; I-8, I-9): over the canary corpus with the blurb switch off, every docs page, the changelog,
    its feed and ``/coverage`` are read (GET and HEAD) with a ``QUERY`` canary in every URL; then a published Terms
    ``next`` is read and accepted on ``/account/terms``. No canary of any class reaches a response, a response header or
    a log line, and the ``QUERY`` canary reaches no table; ``DESC`` never appears while the switch is off. Each route
    answered (the case is live)."""
    import asyncio

    from es.ops import admin
    from tests.support.shell import api_dsn

    monkeypatch.setattr(admin, "versions_on_disk", lambda doc: {"2026-12-01", "2027-02-01"})  # M4b.4's check
    serve_canary_file(archive)
    caplog.set_level(logging.DEBUG)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    run(set_policy_values(db.dsn, {"display_publisher_description": False}))
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)), status=True)
    site = built_site()
    q = f"q={QUERY}"
    paths = [*site.pages, "/changelog.atom", "/coverage"]
    with browser(app) as visitor:
        public = [visitor.get(f"{p}?{q}") for p in paths] + [visitor.head(f"{p}?{q}") for p in paths]
    effective = (db_now(db).date() + timedelta(days=30)).isoformat()
    for version, at in (("2026-12-01", db_now(db).date().isoformat()), ("2027-02-01", effective)):
        asyncio.run(admin._run(admin._parser().parse_args(["terms", "publish", "terms", version, "--effective", at]),
                               api_dsn(db)))  # fmt: skip
    account, token = session_for(db, 7_100_002, login="canary-reader")
    csrf = csrf_token(COOKIE_KEY, session_hash(token))
    with browser(app) as person:
        person.cookies.set(SESSION_COOKIE, token)
        terms = [person.get(f"/account/terms?{q}"), person.head(f"/account/terms?{q}")]
        accepted = person.post(f"/account/terms?{q}", data={"csrf": csrf, "version": "2027-02-01"}, headers=SAME_ORIGIN)
    assert [r.status_code for r in public + terms] == [200] * (2 * len(paths) + 2)
    assert accepted.status_code == 303 and "2027-02-01" in terms[0].text
    assert owner(db, "SELECT tos_version FROM accounts WHERE account_id = %s", [account]) == [("2027-02-01",)]
    responses = [*public, *terms, accepted]
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    for word in (QUERY, token):
        assert run(_tables_holding(db.dsn, word)) == set(), word
        assert word not in logged, word
        for response in responses:
            assert word not in " ".join(f"{k}: {v}" for k, v in response.headers.items()), word
            assert word not in response.text, word
    for word in _words("BODY", "DENY_BODY", "TEASER_BODY", "DESC", "DENY_TEASER"):
        assert all(word not in r.text for r in responses), word
        assert word not in logged, word


def test_the_legal_pages_and_the_leak_paths_carry_no_canary(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    """The legal pages, the transparency page, ``/keys/report-leak`` and the secret-scanning endpoint (M4b.4; §11.5.2
    "a case for each new console route"; REQ-C6-13, REQ-C6-14, REQ-C6-27; I-8, I-9): each is read (GET and HEAD) with a
    ``QUERY`` canary in the URL; the report form is posted the ``KEY`` canary (a well-formed key no account holds), and
    a signed secret-scanning delivery names it with a ``QUERY`` canary as its URL. Neither canary reaches a response, a
    header, a log line or a table. Each route answered (the case is live)."""
    caplog.set_level(logging.DEBUG)
    run(set_policy_values(db.dsn, {"secret_scanning_enabled": True}))
    fake = FakeGitHub()
    app = console_app(db, fake, FakeClock(db_now(db)), status=True)
    q = f"q={QUERY}"
    paths = ["/legal", "/legal/transparency", "/legal/terms", "/legal/terms/2026-12-22", "/keys/report-leak"]
    with browser(app) as visitor:
        pages = [visitor.get(f"{p}?{q}") for p in paths] + [visitor.head(f"{p}?{q}") for p in paths]
        report = visitor.post(f"/keys/report-leak?{q}", data={"key": f"found {KEY} here"}, headers=SAME_ORIGIN)
        body, headers = fake.delivery([KEY], url=f"https://gist.invalid/{QUERY}")
        scanned = visitor.post(f"/internal/github/secret-scanning?{q}", content=body, headers=headers)
        other = [visitor.request(m, f"/internal/github/secret-scanning?{q}")
                 for m in ("GET", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS")]  # fmt: skip
    assert [r.status_code for r in pages] == [200] * (2 * len(paths))
    assert {r.status_code for r in other} == {405}
    assert (report.status_code, scanned.status_code, scanned.json()) == (200, 200, [])
    responses = [*pages, report, scanned, *other]
    product = [r for r in caplog.records if not r.name.startswith(TEST_CLIENT_LOGGER)]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    for word in (QUERY, KEY_WORD):
        assert run(_tables_holding(db.dsn, word)) == set(), word
        assert word not in logged, word
        for response in responses:
            assert word not in " ".join(f"{k}: {v}" for k, v in response.headers.items()), word
            assert word not in response.text, word


def test_every_surface_has_a_case_and_every_case_exists() -> None:
    assert coverage_violations(surfaces()) == []


def test_a_surface_without_a_case_fails_the_coverage_check() -> None:
    """A planted registry entry, MCP tool, webhook event, console route and log sink without a case each fail; so
    does a case for a surface that is gone, and a case naming a test that does not exist."""
    planted = ["endpoint:EP-98", "mcp:search_documents", "webhook:monitor.match", "route:GET /console", "log:es/x.py"]
    found = coverage_violations([*surfaces(), *planted])
    assert [f"{s}: no canary case (§11.5.2)" for s in planted] == [f for f in found if "no canary case" in f]
    stale = {**CASES, "endpoint:EP-99": CASES["endpoint:EP-16"]}
    assert coverage_violations(surfaces(), stale) == ["endpoint:EP-99: a case for a surface that does not exist"]
    missing = {**CASES, "endpoint:EP-16": "tests/canary/test_canaries.py::test_nothing"}
    assert coverage_violations(surfaces(), missing) == [
        "endpoint:EP-16: its case tests/canary/test_canaries.py::test_nothing does not exist"
    ]
