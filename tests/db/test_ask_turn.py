"""The Ask turn over Postgres: retrieval and exclusions, abstaining, quotas, removals during a turn, degraded modes,
idempotency and privacy (M3.5 AC3 to AC5, AC11 to AC13; spec Part 05 §5.9; Part 06 §6.2, §6.3, §6.5, §6.10, §6.11;
REQ-C2-22, REQ-C4-03, REQ-C4-05, REQ-C4-24, REQ-C4-31, REQ-B1-18 and the clauses each test names). Every request runs
the production admission chain; Claude and Voyage are fakes; synthetic text only (I-6)."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import timedelta
from typing import Any

import httpx2
import pytest

from es.config.llm import AskFloors, LlmSettings, load_llm
from es.llm import ask as ask_module
from es.obs.metrics import METRICS
from es.search.pipeline import SearchPipeline
from es.search.query_embedding import RetrievalUnavailableError
from es.shell.request_log import REQUEST_LOGGER
from tests.db.search_rows import remove
from tests.db.test_idempotency import _holding
from tests.db.test_metering import age_counter, counters, events, rebuilt
from tests.db.test_search_pipeline import group
from tests.db.test_usage_quota_headers import quota
from tests.fakes.claude import COUNT, Reply, broken, message, stream
from tests.support.api import assert_problem
from tests.support.ask import BODIES, QUESTION, TITLE, AskWorld, ask_world, cited, reply
from tests.support.claude import seed_budgets
from tests.support.database import Database
from tests.support.shell import db_now, owner
from tests.support.warcgen import canary
from tests.support.xact import NoOpenTransaction

GOOD = "A boat sails. [D1]"
DATELINE = {"title": f"{TITLE} WIREHEAD", "description": "WIRETEASER of the agency story.", "body": None}


def notices(response: Any) -> dict[str, Any]:
    return {n["code"]: n.get("details") for n in response.json()["notices"]}


def lose(world: AskWorld, name: str, change: str) -> None:
    """A change of rights or content that leaves the document listable, with its search rows (§3.5.1)."""
    with world.db.connect() as conn, conn.transaction():
        conn.execute(f"UPDATE documents SET {change} WHERE document_id = %s", [world.docs[name]])  # noqa: S608 -- fixed
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[world.docs[name]]])


def daily(world: AskWorld) -> dict[str, int]:
    return {q: n for (_, q), n in counters(world.db).items() if q != "rerank_daily"}


# ---- AC3, AC4 (REQ-C2-22, REQ-C4-31, REQ-B1-18, REQ-C4-03; REQ-C1-08, REQ-A2-04) -----------------------------------


def test_excluded_documents_ranked_first_are_skipped_counted_and_never_sent(db: Database) -> None:
    """A ``noai`` document, an AP-dateline one and one of each outlet state rank first (newest, equal relevance): none
    of their text reaches Claude, each is counted once under its cause, and the pack is the next documents in order."""
    flags = {"metadata": "rights_class = 'metadata_only'", "disabled": "summary_disabled = true",
             "blocked": "crawl_blocked = true"}  # fmt: skip
    denied = {f"DENYWORD{n}": f"{n}.example" for n in flags}
    world = ask_world(db, {
        "noai": {"body": "DENYWORDnoai sails.", "ai_input": "deny"},
        "wire": DATELINE,
        **{word: {"body": f"{word} sails.", "outlet": domain} for word, domain in denied.items()},
        "open1": {"body": BODIES[0]}, "open2": {"body": BODIES[1]},
    })  # fmt: skip
    for name, change in flags.items():
        owner(db, f"UPDATE outlets SET {change} WHERE domain = %s", [f"{name}.example"])  # noqa: S608 -- fixed text
    world.claude.replies.append(reply("It adds 14 trips. [D1]"))
    response = world.ask(max_documents=2)
    assert notices(response) == {"ai-input-excluded": {"count": 4}, "teaser-only-excluded": {"count": 1}}
    data = response.json()["data"]
    assert [d["document_id"] for d in data["documents"]] == [world.wire("open1"), world.wire("open2")]
    assert data["answer"]["sentences"][0]["citations"][0]["ref_id"] == world.wire("open1")  # D1 maps back
    assert BODIES[0] in world.sent() and "WIRE" not in response.text
    for word in ("DENYWORD", "WIREHEAD", "WIRETEASER", "doc_", "https://"):
        assert not world.claude.saw(word), word
    [row] = world.claude_rows()
    assert row["document_ids"] == [world.docs["open1"], world.docs["open2"]]
    listed = world.get("/v1/search", q="Lakemont harbor ferry").json()["edges"]
    assert world.wire("noai") in {e["node"]["document_id"] for e in listed}  # search still lists it


def test_an_all_denied_top_100_triggers_one_rerun_on_the_same_vector(db: Database) -> None:
    """The 100 best hold no eligible document: the legs run again with the hard predicate, the query is embedded once,
    and the notice keeps the first walk's counts."""
    world = ask_world(db, {
        **{f"no{n}": {"body": f"DENYWORD {n}.", "ai_input": "deny"} for n in range(103)},
        "teaser": DATELINE, "open": {"body": BODIES[0], "title": "Lakemont ferry notes"},
    })  # fmt: skip
    world.claude.replies.append(reply("It adds 14 trips. [D1]"))
    response = world.ask()
    assert [d["document_id"] for d in response.json()["data"]["documents"]] == [world.wire("open")]
    assert notices(response) == {"ai-input-excluded": {"count": 100}}
    assert len(world.embed.calls_to("embed")) == 1 and len(world.rerank.calls_to("rerank")) == 2
    assert not world.claude.saw("DENYWORD") and not world.claude.saw("WIRE")


def test_counting_stops_where_the_pack_filled(db: Database) -> None:
    """An excluded document ranked after the last one the pack took is not counted: after ``max_documents``, and after
    the token budget ended the fill."""
    long = " ".join(f"w{n}" for n in range(700))
    world = ask_world(db, {
        **{f"d{n}": {"body": long} for n in range(5)}, "late": {"body": "x", "ai_input": "deny"},
        "d5": {"body": long}, "d6": {"body": long},
    })  # fmt: skip
    world.claude.replies = [reply(GOOD), reply(GOOD)]
    assert notices(world.ask(max_documents=3)) == {}
    wide = world.ask(max_documents=7)
    assert notices(wide) == {} and len(wide.json()["data"]["documents"]) == 5


def test_filters_reach_retrieval_and_their_notices_the_response(db: Database) -> None:
    world = ask_world(db, {"a": {"body": BODIES[0]}, "b": {"body": BODIES[1], "outlet": "beta.example"}})
    world.claude.replies.append(reply(GOOD))
    response = world.ask(sources=["beta.example", "unknown.example"], published_after="2001-01-01")
    assert [d["document_id"] for d in response.json()["data"]["documents"]] == [world.wire("b")]
    assert notices(response) == {"unknown-source": {"values": ["unknown.example"]}, "window-clamped": None}
    nothing = world.ask(sources=["unknown.example"]).json()["data"]
    assert nothing["refusal"]["reason"] == "ungrounded_no_context"


def test_copies_of_one_story_take_one_place(db: Database) -> None:
    """§6.2: syndication collapse is always on, whatever search's default is."""
    world = ask_world(db)
    with db.connect() as conn:
        group(conn, [world.docs["d1"], world.docs["d2"]], world.docs["d1"])
    data = world.answered(GOOD)
    assert [d["document_id"] for d in data["documents"]] == [world.wire("d1"), world.wire("d3")]


def test_the_window_bounds_what_ask_reads(db: Database) -> None:
    """REQ-F3-03 on EP-06: at ``window_days`` 60 a document 59 days old enters the pack and one 61 days old does not."""
    now = db_now(db)
    world = ask_world(db, {"in": {"body": BODIES[0], "published_at": now - timedelta(days=59)},
                           "out": {"body": BODIES[1], "published_at": now - timedelta(days=61)}})  # fmt: skip
    owner(db, "UPDATE policy_config SET value = '60' WHERE key = 'window_days'")
    world.claude.replies.append(reply(GOOD))
    assert [d["document_id"] for d in world.ask().json()["data"]["documents"]] == [world.wire("in")]


# ---- AC5 (REQ-C4-05): the evidence floor over the API --------------------------------------------------------------


def test_a_floor_abstains_before_any_call(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """Configured floors decide on the turn's own evidence: the rerank scores when rerank ran, else the lexical count
    and the top cosine. An abstained turn sends nothing and returns no documents."""
    world, shipped = ask_world(db), load_llm()

    def floors(*values: float) -> None:
        made = LlmSettings(shipped.model, shipped.routes, AskFloors(*values))
        monkeypatch.setattr(ask_module, "load_llm", lambda: made)

    floors(0.9, 0.0, 0.0)
    data = world.ask("submarine volcano eruption").json()["data"]
    assert data["refusal"]["reason"] == "ungrounded_no_context" and data["documents"] == []
    floors(0.0, 0.99, 0.0)  # rerank did not run and nothing matched lexically
    world.rerank.fail_next("5xx", "5xx", "5xx", "5xx")
    assert world.ask("submarine volcano eruption").json()["data"]["model"] is None
    assert world.claude.calls == [] and daily(world) == {"search_daily": 2}
    world.rerank.faults.clear()
    floors(0.0, 0.0, 1.0)
    data = world.ask(f"{QUESTION} submarine").json()["data"]
    assert len(data["documents"]) == 1 == world.sent().count("<document id=")  # the tail is trimmed


# ---- AC12: removals, degraded modes --------------------------------------------------------------------------------


def test_a_removed_document_never_enters_and_one_removed_during_the_turn_is_not_cited(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-B1-19 and REQ-B2-19 on EP-06. ``d1`` is removed before the turn; ``d2`` while Claude answers: its unit is
    dropped just before it would be served; ``d3`` after its unit passed: the unit leaves with the document."""
    world = ask_world(db, {f"d{n}": {"body": f"Boat {n}0 sails."} for n in range(1, 5)})

    def gone(name: str) -> None:
        with db.connect() as conn:
            remove(conn, [world.docs[name]])

    gone("d1")
    world.claude.before_call = lambda: gone("d2")
    cards = ask_module._cards

    async def late(*args: Any) -> Any:
        gone("d3")
        return await cards(*args)

    monkeypatch.setattr(ask_module, "_cards", late)
    world.claude.replies.append(reply("Boat 20 sails. [D1]", "Boat 30 sails. [D2][D3]", "Boat 40 sails. [D3]"))
    response = world.ask()
    assert world.sent().count("<document id=") == 3 and "Boat 10" not in world.sent()
    data = response.json()["data"]
    assert [s["text"] for s in data["answer"]["sentences"]] == ["Boat 40 sails."]
    assert [d["document_id"] for d in data["documents"]] == [world.wire("d4")]
    assert data["refusal"]["reason"] == "low_confidence_partial"
    assert list(data["citation_health"].values()) == [3, 2, 0.6667]
    assert notices(response) == {}  # a removed document does not exist for the caller: it is not counted


def test_a_unit_is_checked_just_before_it_is_served(db: Database) -> None:
    """§6.5 "Streaming": a unit citing a document removed during the turn takes none of the eight places."""
    world = ask_world(db)

    def gone() -> None:
        with db.connect() as conn:
            remove(conn, [world.docs["d2"]])

    world.claude.before_call = gone
    data = world.answered("Two boats run. [D2]", *[f"Point {w} holds. [D1]" for w in "abcdefgh"])
    assert len(data["answer"]["sentences"]) == 8 and data["citation_health"]["sentences_flagged"] == 1


@pytest.mark.parametrize("change", ["ai_input = 'deny'", "content_class = 'teaser_only', teaser_reason = 'paywall'"])
def test_a_document_denied_or_emptied_during_the_turn_is_neither_cited_nor_listed(db: Database, change: str) -> None:
    """It stays listable, so only the last read sees it (AC1: every citation is ``allow`` with full text)."""
    world = ask_world(db)
    world.claude.before_call = lambda: lose(world, "d2", change)
    data = world.answered("Two boats run. [D2]", GOOD)
    assert cited(data) == [world.wire("d1")]
    assert world.wire("d2") not in {d["document_id"] for d in data["documents"]}


def test_the_reply_is_tested_with_the_configured_k(db: Database) -> None:
    """``verbatim_guard_k`` (Part 02 §2.3) and not its seed: six copied words pass k = 10 and not k = 5."""
    world, copied = ask_world(db), "So the Lakemont board approved 14 extra now. [D1]"
    assert len(world.answered(copied)["answer"]["sentences"]) == 1
    owner(db, "UPDATE policy_config SET value = '5' WHERE key = 'verbatim_guard_k'")
    assert world.answered(copied)["refusal"]["reason"] == "citation_gate_failed"


# ---- the input cap (§6.2) ------------------------------------------------------------------------------------------


def test_documents_the_input_cap_dropped_are_not_listed(db: Database) -> None:
    """``data.documents`` is what Claude received: the last document leaves when the first count is over the cap, and
    a marker that names it no longer resolves."""
    world = ask_world(db)
    world.claude.count_replies.append(Reply(b'{"input_tokens": 9001}'))
    data = world.answered(GOOD, "It closes one berth. [D3]")
    assert world.sent().count("<document id=") == len(data["documents"]) == 2
    assert data["citation_health"]["sentences_flagged"] == 1


def test_a_document_of_endless_words_is_cut_and_answered(db: Database) -> None:
    """§6.2 "A single document always fits": the word estimate cannot see its size, the counts are over the cap with
    every other document gone, and the turn still answers, with no count beyond the two recounts."""
    world = ask_world(db, {"d1": {"body": "The board met. " + '{"a":1,"b":2},' * 4_000}, "d2": {"body": BODIES[1]}})
    world.claude.count_replies = [Reply(b'{"input_tokens": 60000}')] * 2
    data = world.answered("The board met early. [D1]")
    assert cited(data) == [world.wire("d1")] and len(data["documents"]) == 1
    assert len(world.claude.calls_to(COUNT)) == 2 and len(world.sent().encode()) < 14_320
    [row] = world.claude_rows()
    assert row["document_ids"] == [world.docs["d1"]]


# ---- Voyage's calls are metered (§8.6 step 11) ----------------------------------------------------------------------


def voyage_calls(db: Database) -> list[str]:
    rows = owner(db, "SELECT feature::text FROM spend_calls WHERE feature::text NOT IN ('ask', 'summary') ORDER BY 1")
    return [r[0] for r in rows]


def test_every_voyage_call_of_a_turn_is_metered_once(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """A turn with one walk, one whose re-run reranks again, and one whose re-run fails on the database after its first
    run's calls were billed."""
    world = ask_world(db)
    world.claude.replies = [reply(GOOD), reply(GOOD)]
    assert world.ask(max_documents=3).status_code == 200
    one = voyage_calls(db)
    assert len(one) == 2 and len(set(one)) == 2  # the embedding and the rerank
    assert world.ask(f"{QUESTION} again", max_documents=4).status_code == 200  # three are there: a re-run
    two = voyage_calls(db)
    assert len(two) == 5
    search = SearchPipeline.search
    runs: list[Any] = []

    async def fails_second(self: SearchPipeline, request: Any, prepared: Any = None) -> Any:
        runs.append(prepared)
        if prepared is not None:
            raise RetrievalUnavailableError("synthetic")
        return await search(self, request)

    monkeypatch.setattr(SearchPipeline, "search", fails_second)
    assert_problem(world.ask(f"{QUESTION} once more", max_documents=4), "service-unavailable")
    assert len(runs) == 2 and len(voyage_calls(db)) == 7


def test_degraded_retrieval_is_disclosed_and_no_mode_is_a_503(db: Database) -> None:
    """REQ-B1-22's Ask cases: the embedding down, the reranker down, then the database."""
    world = ask_world(db)
    world.claude.replies = [reply(GOOD), reply(GOOD)]
    world.embed.fail_next("5xx", "5xx", "5xx", "5xx")
    assert notices(world.ask())["retrieval-degraded"] == {"served": "lexical"}
    world.embed.faults.clear()
    world.rerank.fail_next("5xx", "5xx", "5xx", "5xx")
    assert "rerank-skipped" in notices(world.ask())
    before = daily(world)
    owner(db, "ALTER TABLE search_docs RENAME TO search_docs_gone")
    assert_problem(world.ask(), "service-unavailable")
    assert daily(world) == before and len(world.claude.bodies()) == 2


def test_no_transaction_is_open_while_a_vendor_is_called(db: Database) -> None:
    world = ask_world(db)
    hook = NoOpenTransaction(db.dsn)
    world.claude.before_call = world.embed.before_call = world.rerank.before_call = hook
    world.claude.replies.append(reply(GOOD))
    assert world.ask().status_code == 200
    assert hook.calls >= 4 and hook.violations == []


# ---- AC13: quotas, budgets, idempotency ----------------------------------------------------------------------------


def test_quotas_follow_the_turn_and_agree_with_ep15_and_the_rebuild(db: Database) -> None:
    """REQ-B1-34, REQ-B1-37, REQ-C1-16, REQ-B1-33, REQ-B1-35, REQ-C4-19: an answered turn, an abstained one, a
    ``NO_ANSWER``, a failed one and one over its quota; counters, the ledger's rebuild, EP-15 and the header agree."""
    world = ask_world(db)
    world.claude.replies = [reply(GOOD), reply("NO_ANSWER"), broken(message(GOOD)[:1])]
    answered = world.ask()
    assert quota(answered)["ask_daily"]["remaining"] == 2 and quota(answered)["search_daily"]["remaining"] == 499
    assert world.ask(sources=["nowhere.example"]).json()["data"]["ai_generated"] is False
    assert daily(world) == {"search_daily": 2, "ask_daily": 1}  # no call: ask_daily is unchanged
    assert world.ask().json()["data"]["refusal"]["reason"] == "ungrounded_no_context"  # after a call: it counts
    assert_problem(world.ask(), "service-unavailable")
    assert daily(world) == {"search_daily": 3, "ask_daily": 2}
    usage = {q["quota"]: q for q in world.get("/v1/usage").json()["data"]["quotas"]}
    assert (usage["ask_daily"]["used"], usage["search_daily"]["used"]) == (2, 3)
    age_counter(db, world.account, "ask_daily", 3)
    sent = len(world.claude.calls)
    refused = world.ask()
    assert (
        assert_problem(refused, "quota-exceeded")["quota"] == "ask_daily"
        and quota(refused)["ask_daily"]["remaining"] == 0
    )
    assert len(world.claude.calls) == sent
    age_counter(db, world.account, "ask_daily", 2)
    stored = {k: n for k, n in counters(db).items() if k[1] != "rerank_daily"}
    assert stored == {k: n for k, n in rebuilt(db).items() if k[1] != "rerank_daily"}
    assert [(e["endpoint_id"], e["quota"]) for e in events(db) if e["endpoint_id"] == 6] == [
        (6, "ask_daily"), (6, "search_daily"), (6, "ask_daily")
    ]  # fmt: skip


def test_at_a_zero_budget_ask_is_a_503_and_search_works(db: Database) -> None:
    """REQ-B1-28, REQ-C4-20: no call, no count, nothing charged; and a budget spent between admission and the call."""
    world = ask_world(db, caps={"llm_month": 0})
    assert assert_problem(world.ask(), "llm-budget-exhausted")["quota_reset"]
    assert world.claude.calls == [] and daily(world) == {}
    assert world.get("/v1/search", q="harbor ferry").status_code == 200


def test_a_budget_spent_during_the_turn_gives_both_units_back(db: Database) -> None:
    asyncio.run(seed_budgets(db.dsn))
    world = ask_world(db)

    def spent() -> None:
        owner(db, "UPDATE spend_budgets SET cap_micro_usd = 1000 WHERE budget = 'llm_day'")

    world.claude.before_call = spent
    assert_problem(world.ask(), "llm-budget-exhausted")
    assert len(world.claude.calls_to(COUNT)) == 1 and world.claude.bodies() == []
    assert daily(world) == {} and events(db) == []


def test_a_retried_turn_makes_one_call_and_a_removed_document_is_not_replayed(db: Database) -> None:
    """REQ-B1-36, REQ-A3-16: the first request is still with Claude when its client gives up and retries."""
    world, idem = ask_world(db), {"Idempotency-Key": "turn-1"}
    entered = threading.Event()
    hold = threading.Event()

    def wait() -> None:
        entered.set()
        assert hold.wait(20)

    world.claude.before_call = wait
    world.claude.replies = [reply(GOOD), reply(GOOD)]
    first: list[Any] = []
    lost = threading.Thread(target=lambda: first.append(world.ask(headers=idem)))
    lost.start()
    try:
        assert entered.wait(20)
        assert_problem(world.ask(headers=idem), "idempotency-in-flight")
    finally:
        hold.set()
        lost.join(20)
    replay = world.ask(headers=idem)
    assert replay.headers["idempotent-replayed"] == "true" and replay.content == first[0].content
    assert len(world.claude.bodies()) == 1 and daily(world) == {"search_daily": 1, "ask_daily": 1}
    with db.connect() as conn:
        remove(conn, [world.docs["d3"]])
    anew = world.ask(headers=idem)
    assert "idempotent-replayed" not in anew.headers and world.wire("d3") not in anew.text
    assert len(world.claude.bodies()) == 2 and daily(world) == {"search_daily": 2, "ask_daily": 2}


# ---- AC11 (REQ-C4-24; REQ-B2-02): privacy --------------------------------------------------------------------------


def test_text_of_a_turn_reaches_claude_and_no_store_log_or_metric(
    db: Database, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A body, a question and a reply canary through an answered, a partly dropped, a broken and a refused turn, the
    loggers at DEBUG. No idempotency key is sent, so nothing may store any of them."""
    monkeypatch.setenv("ANTHROPIC_LOG", "debug")
    caplog.set_level(logging.DEBUG)
    body, question, text = canary("BODY", "ask"), canary("QUERY", "ask"), canary("BODY", "ask-reply")
    text = "".join(chr(ord(c) + 49) if c.isdigit() else c for c in text)  # no digits: the number check would drop it
    world = ask_world(db, {"d1": {"body": f"The boat {body} sails."}})
    replies: list[Reply] = [
        reply(f"{text} sails. [D1]", f"{text} uncited."), broken(message(f"{text} [D1]")[:6], httpx2.ReadError(text)),
        reply(f"{text}. [D1]", stop_reason="refusal", category="cyber"),
    ]  # fmt: skip
    world.claude.replies = replies
    responses = [world.ask(f"{QUESTION} {question}") for _ in range(3)]
    assert [r.status_code for r in responses] == [200, 503, 200]
    assert text in responses[0].text and question in responses[0].text  # the turn's own response holds them
    assert text not in responses[2].text and all(body not in r.text for r in responses)
    assert world.claude.saw(body) and world.claude.saw(question)
    product = [r for r in caplog.records if not r.name.startswith("httpx2")]
    # The question is query text: §2.12 keeps it in the request line of EP-06 alone (es.shell.request_log; M4c.3a).
    requests = [json.loads(r.getMessage()) for r in product if r.name == REQUEST_LOGGER]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product if r.name != REQUEST_LOGGER)
    assert "ask turn" in logged  # the sink is live
    assert [line["endpoint_id"] for line in requests if question in line.get("q", "")] == [6, 6, 6]
    for word in (body, question, text):
        assert word not in logged and word not in METRICS.render(), word
        assert word == question or word not in json.dumps(requests), word
        assert _holding(db, word) == ({"document_texts", "search_text"} if word == body else set()), word


def test_a_reply_split_anywhere_gives_one_answer(db: Database) -> None:
    """Text deltas that split words and markers (§6.13 "Stream") make the same turn as one delta."""
    world = ask_world(db)
    whole = message("It adds 14 trips. [D1]\nBad one.\nA boat sails. [D2]")
    start, delta, end = whole[:5], whole[5], whole[6:]
    text = delta["delta"]["text"]
    pieces = [{**delta, "delta": {"type": "text_delta", "text": text[n : n + 3]}} for n in range(0, len(text), 3)]
    world.claude.replies = [stream(whole), stream([*start, *pieces, *end])]
    one, many = (world.ask().json()["data"] for _ in range(2))
    assert one["answer"] == many["answer"] and one["citation_health"] == many["citation_health"]
    assert len(one["answer"]["sentences"]) == 2
