"""EP-05 over Postgres and the whole admission chain (M3.7 AC1 to AC3, AC7, AC8, AC10, AC11; spec Part 06 §6.8, Part 01
§1.11.1, Part 03 §3.9.3; REQ-B1-25, REQ-C1-24, REQ-C4-14 and the clauses each test names): one generation a document,
what is cached, who pays, and what a change meanwhile does. Claude and Voyage are fakes; synthetic text only (I-6)."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest

from es.db import summaries
from es.db.guard_k import guard_k
from es.llm import summarize as flow
from es.llm.builder import SUMMARY_INPUT_ROOM
from es.llm.spend import any_paid
from es.llm.summarize import STRICTER
from es.llm.system_prompt import system_prompt
from es.obs.metrics import METRICS
from es.shell.metering import QuotaMeter
from tests.db.search_rows import remove
from tests.db.test_idempotency import _holding
from tests.db.test_metering import age_counter, counters, events, rebuilt
from tests.db.test_usage_quota_headers import quota
from tests.fakes.claude import COUNT, USAGE_LIMIT_MESSAGE, Reply, failure, message, paced, stream
from tests.support.api import assert_problem
from tests.support.ask import BODIES, TITLE, AskWorld, ask_world, reply
from tests.support.claude import seed_budgets
from tests.support.database import Database
from tests.support.documents import alias
from tests.support.pins import REPO_ROOT
from tests.support.pipeline import run
from tests.support.shell import db_now, make_keys, owner, quotas_with
from tests.support.summary import ACROSS, COPY, GOOD, TEXT, at_once, post, rows, until
from tests.support.warcgen import canary
from tests.support.xact import NoOpenTransaction

DATELINE = {"title": f"{TITLE} WIREHEAD", "description": "WIRETEASER of the agency story.", "body": None}


def reason(response: Any) -> str:
    return str(assert_problem(response, "summary-not-available", 409)["reason"])


def daily(world: AskWorld, account: Any = None) -> dict[str, int]:
    return {q: n for (a, q), n in counters(world.db).items() if a == (account or world.account)}


def calls(world: AskWorld) -> int:
    return len(world.claude.bodies())


def leases(world: AskWorld) -> int:
    return int(owner(world.db, "SELECT count(*) FROM inflight_leases")[0][0])


def change(world: AskWorld, name: str, setting: str) -> None:
    with world.db.connect() as conn, conn.transaction():
        conn.execute(f"UPDATE documents SET {setting} WHERE document_id = %s", [world.docs[name]])  # noqa: S608 -- fixed
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[world.docs[name]]])


# ---- AC1 (REQ-B1-25): the answer, who pays, and one generation at a time --------------------------------------------


def test_a_summary_is_generated_once_and_then_served_from_the_cache(db: Database) -> None:
    """REQ-B2-33, REQ-C4-32: the labels come from the reply. REQ-B1-17: the text is the served lines, joined."""
    world = ask_world(db)
    world.claude.replies = [GOOD]
    made = world.summarize()
    assert made.status_code == 200, made.text
    body = made.json()
    assert set(body) == {"data", "read_model_watermark", "notices"} and body["notices"] == []
    summary = body["data"]["summary"]
    assert (body["data"]["document_id"], body["data"]["cache"]) == (world.wire("d1"), "generated")
    assert (summary["text"], summary["ai_generated"], summary["model"]) == (TEXT, True, "claude-opus-5-5")
    provenance = summary["provenance"]
    assert (provenance["derivation"], provenance["method_kind"]) == ("generated", "llm")
    assert provenance["derived_from"] == [{"logical_id": world.wire("d1")}]
    assert daily(world) == {"summary_daily": 1} and set(quota(made)) == {"rate_minute", "summary_daily"}

    for hit in (world.summarize(), world.summarize(json={})):
        assert hit.json()["data"] == {**body["data"], "cache": "hit"}
    assert calls(world) == 1 and daily(world) == {"summary_daily": 1, "read_daily": 2} and leases(world) == 0
    read = ("live_read", 2, "read_daily", 200)
    assert [(e["endpoint_class"], e["units"], e["quota"], e["status"]) for e in events(db)] == [
        ("synthesis", 100, "summary_daily", 200), read, read,
    ]  # fmt: skip
    card = world.get(f"/v1/documents/{world.wire('d1')}").json()["data"]
    assert (card["summary"], card["summary_status"]) == (summary, "available")
    [spent] = world.claude_rows()
    assert rows(db)[world.docs["d1"]]["spend_call_id"] == spent["call_id"]
    assert (spent["feature"], spent["account_id"], spent["document_ids"]) == (
        "summary", world.account, [world.docs["d1"]],
    )  # fmt: skip


def test_ten_callers_at_once_make_one_call_and_take_one_unit(db: Database) -> None:
    """The caller that claims the row pays for the generation; the others wait and each pays for a read."""
    world = ask_world(db)
    callers = [(world.account, world.key), *((a, k[0]) for a, k in (make_keys(db, 3600 + n) for n in range(9)))]

    async def all_of_them() -> list[Any]:
        go = asyncio.Event()
        world.claude.replies = [paced(go, *message(TEXT))]
        asking = asyncio.gather(*(post(world, key=key) for _, key in callers))
        await until(lambda: calls(world) == 1)
        go.set()
        return await asking

    answers = run(all_of_them())
    assert [a.status_code for a in answers] == [200] * 10
    cached = [a.json()["data"]["cache"] for a in answers]
    assert sorted(cached) == ["generated"] + ["hit"] * 9 and calls(world) == 1
    for (account, _), how in zip(callers, cached, strict=True):
        assert daily(world, account) == ({"summary_daily": 1} if how == "generated" else {"read_daily": 1})
    assert len(world.claude_rows()) == 1 and leases(world) == 0


def test_an_account_has_one_generation_in_flight(db: Database) -> None:
    """REQ-C4-13: another document is a 429 with the lease's seconds; the document in progress is waited for."""
    world = ask_world(db)

    async def both() -> tuple[Any, Any, Any]:
        go = asyncio.Event()
        world.claude.replies = [paced(go, *message(TEXT))]
        first = asyncio.create_task(post(world))
        await until(lambda: calls(world) == 1)
        refused = await post(world, "d2")
        same = asyncio.create_task(post(world))
        await asyncio.sleep(0.2)
        go.set()
        return await first, refused, await same

    first, refused, same = run(both())
    problem = assert_problem(refused, "rate-limited", 429)
    assert problem["quota"] == "summary_concurrent" and 50 < problem["retry_after"] <= 70
    assert (first.json()["data"]["cache"], same.json()["data"]["cache"]) == ("generated", "hit")
    assert calls(world) == 1 and daily(world) == {"summary_daily": 1, "read_daily": 1}
    assert set(rows(db)) == {world.docs["d1"]}


def test_who_finds_a_generation_running_takes_no_lease(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    world = ask_world(db)
    _, [other] = make_keys(db, 3700)
    generate, tried = flow._generate, list[UUID | None]()

    async def noted(svc: Any, seen: Any, unit: Any, caller: Any, notices: Any) -> Any:
        tried.append(caller.account_id)
        return await generate(svc, seen, unit, caller, notices)

    async def both() -> list[Any]:
        go = asyncio.Event()
        world.claude.replies = [paced(go, *message(TEXT))]
        first = asyncio.create_task(post(world))
        await until(lambda: calls(world) == 1)
        second = asyncio.create_task(post(world, key=other))
        await asyncio.sleep(0.7)  # it has looked twice
        go.set()
        return [await first, await second]

    monkeypatch.setattr(flow, "_generate", noted)
    assert [a.json()["data"]["cache"] for a in run(both())] == ["generated", "hit"]
    assert tried == [world.account]


def test_an_accounts_own_requests_for_one_document_wait_for_it(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """None of them sees the row when it looks first, because the one that has the lease still has to claim it."""
    world = ask_world(db)
    claim = flow._Generation.claim

    async def late(self: Any, sha256: bytes) -> bool:
        await asyncio.sleep(0.4)
        return await claim(self, sha256)

    monkeypatch.setattr(flow._Generation, "claim", late)
    world.claude.replies = [paced(0.3, *message(TEXT))]
    answers = run(at_once([post(world) for _ in range(5)]))
    assert sorted(a.json()["data"]["cache"] for a in answers) == ["generated"] + ["hit"] * 4
    assert calls(world) == 1 and daily(world) == {"summary_daily": 1, "read_daily": 4} and leases(world) == 0


def test_the_quota_bounds_generations_and_agrees_with_ep15(db: Database, tmp_path: Path) -> None:
    """REQ-B1-33's ``summary_daily`` leg: EP-15 shows the counter that EP-05 charged."""
    world = ask_world(db, quotas=quotas_with(tmp_path, summary_daily=1))
    world.claude.replies = [GOOD]
    assert world.summarize().status_code == 200
    problem = assert_problem(world.summarize("d2"), "quota-exceeded", 429)
    assert problem["quota"] == "summary_daily" and calls(world) == 1
    assert world.summarize().json()["data"]["cache"] == "hit"  # the cache needs no generation unit
    assert daily(world) == {"summary_daily": 1, "read_daily": 1} and leases(world) == 0 and len(rows(db)) == 1
    shown = world.get("/v1/usage").json()["data"]["quotas"]
    assert {q["quota"]: q["used"] for q in shown}["summary_daily"] == 1


def test_a_hit_needs_its_read_unit(db: Database) -> None:
    world = ask_world(db)
    world.claude.replies = [GOOD]
    assert world.summarize().status_code == 200
    age_counter(db, world.account, "read_daily", 100_000)
    assert assert_problem(world.summarize(), "quota-exceeded", 429)["quota"] == "read_daily"


def test_at_a_zero_budget_a_generation_is_a_503_and_the_cache_is_served(db: Database) -> None:
    """REQ-B1-28, REQ-C4-20, REQ-C4-21: the month's cap is 0 after a summary and a negative were stored."""
    world = ask_world(db)
    world.claude.replies = [GOOD, reply("NO_SUMMARY")]
    assert world.summarize("d1").status_code == 200 and reason(world.summarize("d2")) == "not_summarizable"
    owner(db, "UPDATE spend_budgets SET cap_micro_usd = 0 WHERE budget LIKE 'llm%%' OR budget = 'variable_month'")
    before, asked = daily(world), len(world.claude.calls)
    problem = assert_problem(world.summarize("d3"), "llm-budget-exhausted", 503)
    assert problem["retry_after"] > 0 and "quota_reset" in problem
    assert len(world.claude.calls) == asked and daily(world) == before and leases(world) == 0
    assert set(rows(db)) == {world.docs["d1"], world.docs["d2"]}
    assert world.summarize("d1").json()["data"]["cache"] == "hit"
    assert reason(world.summarize("d2")) == "not_summarizable" and len(world.claude.calls) == asked
    features = world.get("/v1/usage").json()["data"]["llm_features"]
    assert features["summary"]["status"] == "suspended" and features["summary"]["resumes_at"]


# ---- AC2 (REQ-C4-14, REQ-B2-04, REQ-B1-17, REQ-C4-10): the gate, the second generation, the negatives ----------------


@pytest.mark.parametrize("copied", [COPY, ACROSS], ids=["12-words", "18-over-two-lines"])
def test_a_copy_twice_is_refused_cached_without_text_and_paid_once(db: Database, copied: Reply) -> None:
    """REQ-B1-34, REQ-B1-37, REQ-C6-19, REQ-C1-16, REQ-A3-15: the paid 409 keeps one unit and writes its event, the
    cached one neither, and the ledger rebuilds the counters."""
    world = ask_world(db)
    world.claude.replies = [copied, copied]
    assert reason(world.summarize()) == "quality_gate_failed"
    assert calls(world) == 2 and daily(world) == {"summary_daily": 1}
    row = rows(db)[world.docs["d1"]]
    assert (row["state"], row["text"], row["lease_expires_at"]) == ("failed", None, None) and row["generated_at"]
    [event] = events(db)
    assert (event["status"], event["quota"], event["units"]) == (409, "summary_daily", 100)

    again = world.summarize()
    assert reason(again) == "quality_gate_failed" and calls(world) == 2  # no third call
    assert daily(world) == {"summary_daily": 1} and len(events(db)) == 1
    assert rebuilt(db) == counters(db) == {(world.account, "summary_daily"): 1}
    assert not _holding(db, "approved 14 extra") - {"document_texts"}
    card = world.get(f"/v1/documents/{world.wire('d1')}").json()["data"]
    assert (card["summary"], card["summary_status"]) == (None, "not_generated")


def test_the_request_is_the_versioned_prompt_and_the_summary_template(db: Database) -> None:
    """AC6 (REQ-B2-35's M3.7 leg): what reaches Claude, member by member. The system prompt is §6.15's text unchanged,
    with its attribution rule; the user turn is the ``Task: SUMMARY`` template, and the second one adds §6.8's line."""
    world = ask_world(db, {"d1": {"body": "Boats run & rest.", "description": "A <b>note</b>.", "title": "Ferry plan"}})
    [(day,)] = owner(db, "SELECT (published_at AT TIME ZONE 'UTC')::date::text FROM documents")
    world.claude.replies = [COPY, GOOD]
    assert world.summarize().status_code == 200
    prompt = system_prompt()
    assert (prompt.version, "attribute" in prompt.text.lower()) == (2, True)  # version 2 ships since M3.9 (ADR-059)
    turn = (
        f'Task: SUMMARY\n<document id="D1" outlet="Synthetic alpha.example" published="{day}">\n'
        "<headline>Ferry plan</headline>\n<description>A &lt;b&gt;note&lt;/b&gt;.</description>\n"
        "<body>\nBoats run &amp; rest.\n</body>\n</document>"
    )
    assert world.claude.bodies() == [
        {
            "model": "claude-opus-5-5", "max_tokens": 1_500, "stream": True, "thinking": {"type": "adaptive"},
            "output_config": {"effort": "low"},
            "system": [{"type": "text", "text": prompt.text, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}],
        }
        for content in (turn, f"{turn}\n{STRICTER}")
    ]  # fmt: skip
    assert STRICTER in (REPO_ROOT / "docs/spec_src/06_llm-features.md").read_text(encoding="utf-8")


def test_one_failure_is_generated_again_with_the_stricter_line(db: Database) -> None:
    """The system prompt stays the same; each call has its own reservation and settlement, and the request one unit."""
    world = ask_world(db)
    world.claude.replies = [COPY, GOOD]
    made = world.summarize()
    assert made.json()["data"]["summary"]["text"] == TEXT and daily(world) == {"summary_daily": 1}
    first, second = world.claude.bodies()
    assert first["system"] == second["system"]
    assert second["messages"][0]["content"] == f"{first['messages'][0]['content']}\n{STRICTER}"
    spent = world.claude_rows()
    assert len({r["call_id"] for r in spent}) == 2 and {r["state"] for r in spent} == {"settled"}
    assert rows(db)[world.docs["d1"]]["spend_call_id"] == spent[-1]["call_id"]


def test_the_reply_is_tested_with_the_k_in_force(db: Database) -> None:
    """REQ-B2-05: ``verbatim_guard_k`` and not its seed: six copied words pass k = 10 and not k = 5."""
    world, copied = ask_world(db), reply("So the Lakemont board approved 14 extra now.")
    owner(db, "UPDATE policy_config SET value = '5' WHERE key = 'verbatim_guard_k'")
    world.claude.replies = [copied] * 2
    assert reason(world.summarize()) == "quality_gate_failed"
    owner(db, "UPDATE policy_config SET value = '10' WHERE key = 'verbatim_guard_k'")
    world.claude.replies = [copied]
    assert world.summarize().status_code == 200


def test_a_call_that_is_not_settled_yet_counts_as_paid(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """The settlement failed after the reply: the sweep will settle it at its full amount."""
    world = ask_world(db)

    async def unsettled(conn: Any, call_ids: Any) -> bool:
        owner(db, "UPDATE spend_calls SET state = 'reserved', settled_at = NULL, settled_micro_usd = NULL "
                  "WHERE provider = 'anthropic'")  # fmt: skip
        return await any_paid(conn, call_ids)

    monkeypatch.setattr(flow, "any_paid", unsettled)
    world.claude.replies = [reply("NO_SUMMARY")]
    assert reason(world.summarize()) == "not_summarizable" and daily(world) == {"summary_daily": 1}


@pytest.mark.parametrize(
    ("replies", "state", "why"),
    [
        ([reply("NO_SUMMARY")], "unsummarizable", "not_summarizable"),
        ([reply("A boat sails.", stop_reason="refusal", category="cyber")], "unsummarizable", "not_summarizable"),
        ([COPY, reply("NO_SUMMARY")], "unsummarizable", "not_summarizable"),
        # Whole lines that would pass: a reply cut off at max_tokens fails all the same.
        ([reply("A boat sails.", "It sai", stop_reason="max_tokens")] * 2, "failed", "quality_gate_failed"),
    ],
    ids=["sentinel", "decline", "sentinel-at-the-second", "max-tokens"],
)
def test_what_claude_cannot_summarize_is_cached_without_text(
    db: Database, replies: list[Reply], state: str, why: str
) -> None:
    world = ask_world(db)
    world.claude.replies = list(replies)
    assert [reason(world.summarize()), reason(world.summarize())] == [why, why]
    assert calls(world) == len(replies) and daily(world) == {"summary_daily": 1} and len(events(db)) == 1
    assert (rows(db)[world.docs["d1"]]["state"], rows(db)[world.docs["d1"]]["text"]) == (state, None)


def test_a_409_whose_call_cost_nothing_gives_its_unit_back(db: Database) -> None:
    world = ask_world(db)
    free = {"input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    nothing = reply("NO_SUMMARY", usage=free, output_tokens=0)
    world.claude.replies = [nothing]
    assert reason(world.summarize()) == "not_summarizable"
    assert [r["settled_micro_usd"] for r in world.claude_rows()] == [0]
    assert daily(world) == {} and events(db) == []
    world.claude.replies = [COPY, nothing]  # the first call cost something, though the second one did not
    assert reason(world.summarize("d2")) == "not_summarizable" and daily(world) == {"summary_daily": 1}


# ---- AC3 (REQ-C1-24): validity, the single flight, a lease that lapsed ----------------------------------------------


@pytest.mark.parametrize(
    "stale",
    ["model = 'claude-older'", "prompt_version = 0", "guard_version = 0", "source_sha256 = sha256('another body')"],
    ids=["model", "prompt", "guard", "body"],
)
@pytest.mark.parametrize("negative", [False, True], ids=["ready", "failed"])
def test_a_row_of_another_key_is_generated_anew(db: Database, stale: str, negative: bool) -> None:
    world = ask_world(db)
    world.claude.replies = [COPY, COPY, GOOD] if negative else [GOOD, GOOD]
    world.summarize()
    owner(db, f"UPDATE summaries SET {stale}")  # noqa: S608 -- fixed
    assert world.get(f"/v1/documents/{world.wire('d1')}").json()["data"]["summary"] is None
    asked = calls(world)
    assert world.summarize().json()["data"]["cache"] == "generated" and calls(world) == asked + 1
    assert world.summarize().json()["data"]["cache"] == "hit" and len(rows(db)) == 1


def test_a_failed_row_stands_for_seven_days(db: Database) -> None:
    world = ask_world(db)
    world.claude.replies = [COPY, COPY, GOOD]
    assert reason(world.summarize()) == "quality_gate_failed"
    owner(db, "UPDATE summaries SET generated_at = now() - interval '7 days' + interval '5 minutes'")
    assert reason(world.summarize()) == "quality_gate_failed"
    owner(db, "UPDATE summaries SET generated_at = now() - interval '7 days'")
    assert world.summarize().json()["data"]["cache"] == "generated"


def dead_holder(world: AskWorld, *, lapsed: bool) -> None:
    """A row claimed by a request that died."""
    owner(world.db, "INSERT INTO summaries (document_id, state, lease_expires_at, owner_request_id, source_sha256, "
                    "model, prompt_version, guard_version) SELECT document_id, 'generating', "
                    "now() + %s, %s, body_sha256, 'claude-opus-5-5', 1, 1 FROM documents WHERE document_id = %s",
          [timedelta(seconds=-1 if lapsed else 60), uuid4(), world.docs["d1"]])  # fmt: skip


def test_a_dead_holders_row_is_taken_over_once_its_lease_lapsed(db: Database) -> None:
    """By a request that comes later, and by the first of those that wait."""
    world = ask_world(db)
    world.claude.replies = [GOOD, GOOD]
    dead_holder(world, lapsed=True)
    assert world.summarize().json()["data"]["cache"] == "generated"
    owner(db, "DELETE FROM summaries")
    dead_holder(world, lapsed=False)
    others = [key for _, [key] in (make_keys(db, 3700 + n) for n in range(3))]

    async def waiting() -> list[Any]:
        asking = asyncio.create_task(at_once([post(world, key=key) for key in others]))
        await asyncio.sleep(1)
        assert calls(world) == 1
        owner(db, "UPDATE summaries SET lease_expires_at = now()")
        return await asking

    assert sorted(a.json()["data"]["cache"] for a in run(waiting())) == ["generated", "hit", "hit"]
    assert calls(world) == 2


def test_those_who_waited_for_a_failure_answer_503_and_start_nothing(db: Database) -> None:
    world = ask_world(db)
    _, [other] = make_keys(db, 3800)

    async def one_fails(then: str | None) -> Any:
        go = asyncio.Event()
        world.claude.replies = [replace(failure(400, "invalid_request_error"), hold=go), GOOD]
        asked = calls(world)
        first = asyncio.create_task(post(world))
        await until(lambda: calls(world) == asked + 1)
        waits = asyncio.create_task(post(world, key=other))
        await asyncio.sleep(0.3)
        if then:
            owner(db, then)
        go.set()
        assert assert_problem(await first, "service-unavailable", 503)
        answer = await waits
        assert calls(world) == asked + 1 and rows(db) == {}
        return answer

    assert assert_problem(run(one_fails(None)), "service-unavailable", 503)["retry_after"] == 5
    spent = "UPDATE spend_budgets SET cap_micro_usd = 0 WHERE budget = 'llm_day'"
    assert_problem(run(one_fails(spent)), "llm-budget-exhausted", 503)
    assert counters(db) == {} and events(db) == [] and leases(world) == 0


def test_a_wait_ends(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (flow.POLL_S, flow.WAIT_S) == (0.5, 40.0)
    monkeypatch.setattr(flow, "POLL_S", 0.05)
    monkeypatch.setattr(flow, "WAIT_S", 0.3)
    world = ask_world(db)
    dead_holder(world, lapsed=False)
    assert_problem(world.summarize(), "service-unavailable", 503)
    assert world.claude.calls == [] and counters(db) == {} and len(rows(db)) == 1


# ---- AC7, AC8 (REQ-B1-18, REQ-C4-31, REQ-B2-02, REQ-B2-19, REQ-F3-03): which documents -------------------------------


def test_a_document_that_may_not_be_sent_is_a_409_without_a_call(db: Database) -> None:
    """The rights come before the missing text (§6.2's table), and an AP-dateline document is never summarized."""
    world = ask_world(
        db,
        {
            "noai": {"body": "NOAIBODY text.", "ai_input": "deny", "outlet": "noai.example"},
            "noai_teaser": {"body": None, "ai_input": "deny", "outlet": "noai.example"},
            "wire": DATELINE,
            "meta": {"body": "METABODY text.", "outlet": "meta.example"},
            "off": {"body": "OFFBODY text.", "outlet": "off.example"},
            "blocked": {"body": "BLOCKEDBODY text.", "outlet": "blocked.example"},
        },
    )
    for domain, setting in (("meta", "rights_class = 'metadata_only'"), ("off", "summary_disabled = true"),
                            ("blocked", "crawl_blocked = true")):  # fmt: skip
        owner(db, f"UPDATE outlets SET {setting} WHERE domain = %s", [f"{domain}.example"])  # noqa: S608 -- fixed
    found = {name: reason(world.summarize(name)) for name in world.docs}
    assert found == dict.fromkeys(world.docs, "ai_input_denied") | {"wire": "text_unavailable"}
    assert world.claude.calls == [] and counters(db) == {} and events(db) == [] and rows(db) == {}


def test_a_document_that_is_not_listable_answers_like_an_unknown_one(db: Database) -> None:
    """REQ-B2-19, REQ-F3-03 and REQ-B2-02 on EP-05: a removed document with a summary, and one older than
    ``window_days`` 60, are the 404 of an id never stored."""
    owner(db, "UPDATE policy_config SET value = '60' WHERE key = 'window_days'")
    now = db_now(db)
    body: dict[str, Any] = {"body": BODIES[0]}
    old = {f"old{days}": body | {"published_at": now - timedelta(days=days)} for days in (59, 61)}
    world = ask_world(db, {"d1": body} | old)
    world.claude.replies = [GOOD, GOOD]
    assert world.summarize("d1").status_code == world.summarize("old59").status_code == 200
    with db.connect() as conn:
        remove(conn, [world.docs["d1"]])
    asked = len(world.claude.calls)
    unknown = assert_problem(world.summarize(f"doc_{world.docs['d1']}"[:-4] + "0000"), "not-found", 404)
    for name in ("d1", "old61"):
        problem = assert_problem(world.summarize(name), "not-found", 404)
        assert {k: v for k, v in problem.items() if k not in ("instance", "request_id")} == {
            k: v for k, v in unknown.items() if k not in ("instance", "request_id")
        }
    assert len(world.claude.calls) == asked and daily(world) == {"summary_daily": 2}


def test_a_merged_id_is_answered_by_its_survivor(db: Database) -> None:
    world = ask_world(db)
    merged = UUID(int=world.docs["d2"].int ^ 1)
    with db.connect() as conn:
        alias(conn, merged, world.docs["d1"])
    world.claude.replies = [GOOD]
    body = world.summarize(f"doc_{merged}").json()
    assert body["data"]["document_id"] == world.wire("d1")
    assert [(n["code"], n["details"]) for n in body["notices"]] == [("document-merged", {"ids": [f"doc_{merged}"]})]


@pytest.mark.parametrize(
    ("then", "answer"),
    [
        ("removed", "not-found"),
        ("ai_input = 'deny', ai_input_basis = 'page_signal'", "ai_input_denied"),
        ("body_sha256 = sha256('new body')", "service-unavailable"),
        ("lost", "service-unavailable"),
    ],
    ids=["removed", "denied", "new-body", "taken-over"],
)
@pytest.mark.parametrize("said", [GOOD, reply("NO_SUMMARY")], ids=["text", "sentinel"])
def test_an_outcome_about_what_changed_meanwhile_is_thrown_away(
    db: Database, then: str, answer: str, said: Reply
) -> None:
    """REQ-B2-19, §6.8 step 7: the change comes while Claude answers."""
    world = ask_world(db)

    def meanwhile() -> None:
        if not world.claude.bodies() and world.claude.calls:  # the Messages call, after the count
            if then == "removed":
                with db.connect() as conn:
                    remove(conn, [world.docs["d1"]])
            elif then == "lost":
                owner(db, "UPDATE summaries SET owner_request_id = %s", [uuid4()])
            else:
                change(world, "d1", then)

    world.claude.before_call = meanwhile
    world.claude.replies = [said]
    response = world.summarize()
    if answer == "ai_input_denied":
        assert reason(response) == answer
    else:
        assert_problem(response, answer)
    assert calls(world) == 1 and TEXT not in response.text and counters(db) == {} and events(db) == []
    assert [r["state"] for r in rows(db).values()] == (["generating"] if then == "lost" else []) and leases(world) == 0


def during_the_claim(monkeypatch: pytest.MonkeyPatch, act: Callable[[], None]) -> None:
    """``act`` after the request looked, before its row exists."""

    async def acting(conn: Any) -> int:
        act()
        return await guard_k(conn)

    monkeypatch.setattr(flow, "guard_k", acting)


def test_a_body_replaced_before_the_claim_is_not_sent(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """There was no row for the re-capture to delete, and a text about the new body could not be stored."""
    world = ask_world(db)
    during_the_claim(monkeypatch, lambda: change(world, "d1", "body_sha256 = sha256('new body')"))
    assert_problem(world.summarize(), "service-unavailable", 503)
    assert calls(world) == 0 and rows(db) == {} and counters(db) == {} and leases(world) == 0


def test_a_document_purged_before_the_claim_is_a_404(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    world = ask_world(db)

    def purge(document: UUID) -> None:
        owner(db, "SELECT purge_documents(%s)", [[document]])

    during_the_claim(monkeypatch, lambda: purge(world.docs["d1"]))
    assert_problem(world.summarize(), "not-found", 404)
    assert calls(world) == 0 and counters(db) == {} and leases(world) == 0


@pytest.mark.parametrize("step", ["claim", "complete"])
def test_a_database_failure_is_a_503_that_leaves_nothing(
    db: Database, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    world = ask_world(db)

    async def failing(*args: Any, **kwargs: Any) -> Any:
        raise psycopg.OperationalError("synthetic")

    monkeypatch.setattr(summaries, step, failing)
    world.claude.replies = [GOOD]
    assert_problem(world.summarize(), "service-unavailable", 503)
    assert rows(db) == {} and counters(db) == {} and events(db) == [] and leases(world) == 0


def test_a_lost_claims_unit_goes_back_although_the_request_is_cut(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = ask_world(db)
    refund, refunding = QuotaMeter._refund, asyncio.Event()

    async def lost(self: Any, sha256: bytes) -> bool:
        return False

    async def slow(self: QuotaMeter, *args: Any) -> bool:
        refunding.set()
        await asyncio.sleep(0.3)
        return await refund(self, *args)

    async def cut() -> None:
        asking = asyncio.create_task(post(world))
        await refunding.wait()
        assert daily(world) == {"summary_daily": 1}
        asking.cancel()
        await asyncio.wait({asking})
        await world.app.state.es.services.closing.drain()

    monkeypatch.setattr(flow._Generation, "claim", lost)
    monkeypatch.setattr(QuotaMeter, "_refund", slow)
    run(cut())
    assert counters(db) == {} and leases(world) == 0


def test_a_holder_that_lost_its_row_makes_no_second_call(db: Database) -> None:
    world = ask_world(db)
    world.claude.replies = [COPY, GOOD]
    other = uuid4()

    def lose() -> None:
        owner(db, "UPDATE summaries SET owner_request_id = %s", [other])

    world.claude.before_call = lose
    assert_problem(world.summarize(), "service-unavailable", 503)
    assert calls(world) == 1 and rows(db)[world.docs["d1"]]["owner_request_id"] == other


# ---- AC8: Claude fails, the deadline, the slots, the vendor's limit --------------------------------------------------


def test_a_provider_failure_is_a_503_that_leaves_nothing(db: Database) -> None:
    """REQ-C4-12: one retry before output. The next request may generate at once."""
    world = ask_world(db)
    world.claude.replies = [failure(529, "overloaded_error")] * 2 + [GOOD]
    assert_problem(world.summarize(), "service-unavailable", 503)
    assert calls(world) == 2 and rows(db) == {} and counters(db) == {} and events(db) == [] and leases(world) == 0
    assert world.summarize().json()["data"]["cache"] == "generated"


def test_a_reply_that_breaks_off_is_no_summary(db: Database) -> None:
    world = ask_world(db)
    world.claude.replies = [stream(message(TEXT)[:6])]
    assert_problem(world.summarize(), "service-unavailable", 503)
    assert calls(world) == 1 and rows(db) == {} and daily(world) == {}


def test_a_call_ends_at_the_summary_deadline(db: Database) -> None:
    world = ask_world(db)
    limits = world.app.state.es.services.limits
    assert (limits.summary.whole_s, limits.summary_lease_s) == (30.0, 70.0)
    world.limit(summary={"whole_s": 1.5, "start_s": 1.0, "least_left_s": 1.0})
    events_sent = message(TEXT)
    world.claude.replies = [paced(*events_sent[:6], 20.0, *events_sent[6:])]
    assert_problem(world.summarize(), "service-unavailable", 503)
    assert len(world.claude.closed) == 1 and rows(db) == {} and leases(world) == 0
    assert [r["error"] for r in world.claude_rows()] == ["deadline"]


def test_each_generation_has_the_rows_lease_anew_and_ends_before_it(db: Database) -> None:
    """The row lives 40 s from its claim and 40 s from the second generation's start; a call ends ``margin_s`` before
    its row does."""
    world = ask_world(db)
    left: list[float] = []

    def note() -> None:
        [(seconds,)] = owner(db, "SELECT extract(epoch FROM lease_expires_at - now())::float FROM summaries")
        left.append(seconds)
        owner(db, "UPDATE summaries SET lease_expires_at = now() + interval '5 seconds'")

    world.claude.before_call = note
    world.claude.replies = [COPY, GOOD]
    assert world.summarize().status_code == 200
    assert len(left) == 4 and all(30 < x <= 40 for x in (left[0], left[2]))  # a count and a call each
    world.claude.before_call = None
    world.limit(margin_s=39.0, summary={"start_s": 0.5, "least_left_s": 0.1})
    events_sent = message(TEXT)
    world.claude.replies = [paced(*events_sent[:6], 20.0, *events_sent[6:])]
    assert_problem(world.summarize("d2"), "service-unavailable", 503)
    assert [r["error"] for r in world.claude_rows()][-1] == "deadline"


@pytest.mark.parametrize("refusal", [
    failure(400, "invalid_request_error", USAGE_LIMIT_MESSAGE),
    failure(429, "rate_limit_error", code="enforced_spend_limit_reached"),
])  # fmt: skip
def test_a_vendor_spend_refusal_is_a_503_after_one_call(db: Database, refusal: Reply) -> None:
    """REQ-D1-04 on EP-05."""
    world = ask_world(db)
    world.claude.replies = [refusal, GOOD]
    assert_problem(world.summarize(), "llm-budget-exhausted", 503)
    assert calls(world) == 1 and rows(db) == {} and daily(world) == {}
    assert_problem(world.summarize("d2"), "llm-budget-exhausted", 503)
    assert calls(world) == 1


def test_a_summary_holds_one_slot_over_both_generations(db: Database) -> None:
    """REQ-C4-13: the stream beyond the slots is refused, also while a summary generates for the second time."""
    world = ask_world(db)
    world.limit(claude_slots=1)
    _, [other] = make_keys(db, 3900)

    async def both() -> tuple[Any, Any]:
        go = asyncio.Event()
        world.claude.replies = [COPY, paced(go, *message(TEXT))]
        first = asyncio.create_task(post(world))
        await until(lambda: calls(world) == 2)
        refused = await post(world, "d2", other)
        go.set()
        return await first, refused

    made, refused = run(both())
    assert made.status_code == 200 and assert_problem(refused, "service-unavailable", 503)["retry_after"] == 5
    assert calls(world) == 2 and set(rows(db)) == {world.docs["d1"]} and daily(world) == {"summary_daily": 1}
    assert len(counters(db)) == 1 and leases(world) == 0


def test_a_request_that_the_server_cuts_frees_what_it_held(db: Database) -> None:
    world = ask_world(db)

    async def cut() -> None:
        world.claude.replies = [paced(*message(TEXT)[:3], 20.0)]
        asking = asyncio.create_task(post(world))
        await until(lambda: calls(world) == 1 and rows(db) != {})
        asking.cancel()
        await asyncio.wait({asking})
        await world.app.state.es.services.closing.drain()

    run(cut())
    assert rows(db) == {} and leases(world) == 0 and daily(world) == {}
    assert [r["state"] for r in world.claude_rows()] != ["reserved"]


# ---- AC11 (REQ-B1-36, REQ-A3-16): retries ----------------------------------------------------------------------------


def test_a_request_retried_through_timeouts_makes_one_call_and_one_charge(db: Database) -> None:
    """The client gives up twice while the first request is with Claude, and retries with its key."""
    world, idem = ask_world(db), {"Idempotency-Key": "summary-1"}
    entered, hold = threading.Event(), threading.Event()

    def wait() -> None:
        entered.set()
        assert hold.wait(20)

    world.claude.before_call = wait
    world.claude.replies = [GOOD, GOOD]
    first: list[Any] = []
    lost = threading.Thread(target=lambda: first.append(world.summarize(headers=idem)))
    lost.start()
    try:
        assert entered.wait(20)
        for _ in range(2):
            assert_problem(world.summarize(headers=idem), "idempotency-in-flight", 409)
    finally:
        hold.set()
        lost.join(20)
    replay = world.summarize(headers=idem)
    assert replay.headers["idempotent-replayed"] == "true" and replay.content == first[0].content
    assert calls(world) == 1 and daily(world) == {"summary_daily": 1} and len(rows(db)) == 1
    with db.connect() as conn:
        remove(conn, [world.docs["d1"]])
    assert_problem(world.summarize(headers=idem), "not-found", 404)  # a replay never shows a removed document


def test_a_paid_409_is_not_stored_for_replay_and_its_retry_is_free(db: Database) -> None:
    world, idem = ask_world(db), {"Idempotency-Key": "summary-2"}
    world.claude.replies = [reply("NO_SUMMARY")]
    for _ in range(2):
        again = world.summarize(headers=idem)
        assert reason(again) == "not_summarizable" and "idempotent-replayed" not in again.headers
    assert calls(world) == 1 and daily(world) == {"summary_daily": 1}


# ---- the input (REQ-C4-14, REQ-B2-35) -------------------------------------------------------------------------------


def sentences(count: int, word: str = "harbor") -> str:
    return " ".join(f"The {word} story number {n} goes on for a while here." for n in range(count))


def test_the_input_is_the_lead_of_the_body_inside_the_cap(db: Database) -> None:
    """3,000 tokens by estimate; over the cap the body is cut in proportion, and after two cuts to the byte bound."""
    world = ask_world(db, {"d1": {"body": sentences(400)}})
    world.claude.replies = [GOOD]
    world.summarize()
    sent = world.sent()
    words = len(sent.partition("<body>")[2].partition("</body>")[0].split())
    assert sent.startswith('Task: SUMMARY\n<document id="D1"') and 1_300 < words <= 1_363
    cap = system_prompt().tokens + SUMMARY_INPUT_ROOM
    assert cap == 4_072  # S 972 of prompt version 2 + 3,100 (4,029 at version 1)

    owner(db, "DELETE FROM summaries")
    over = Reply(f'{{"input_tokens": {cap + SUMMARY_INPUT_ROOM}}}'.encode())  # twice the room: half of the body goes
    world.claude.count_replies = [over]
    world.claude.replies = [GOOD]
    assert world.summarize().status_code == 200
    half = len(world.sent().partition("<body>")[2].partition("</body>")[0].split())
    assert words * 0.45 < half <= words * 0.5

    owner(db, "DELETE FROM summaries")
    counted = len(world.claude.calls_to(COUNT))
    world.claude.count_replies = [over] * 5
    world.claude.replies = [GOOD]
    assert world.summarize().status_code == 200
    assert len(world.claude.calls_to(COUNT)) == counted + 3
    assert (len(world.sent().encode()) + len(system_prompt().text.encode())) / 1.6 + 50 <= cap
    assert world.claude_rows()[-1]["state"] == "settled"


def test_a_body_without_spaces_is_cut_by_size(db: Database) -> None:
    world = ask_world(db, {"d1": {"body": "長" * 30_000}})
    world.claude.count_replies = [Reply(b"{}", 500)] * 3
    world.claude.replies = [GOOD]
    assert world.summarize().status_code == 200
    assert (len(world.sent().encode()) + len(system_prompt().text.encode())) / 1.6 + 50 <= 4_072


def test_the_copy_check_covers_the_body_that_was_not_sent(db: Database) -> None:
    tail = "Nobody at the ticket office expected such a long and quiet winter this time around."
    world = ask_world(db, {"d1": {"body": f"{sentences(300)} {tail}"}})
    world.claude.replies = [reply(tail), reply(tail)]
    assert reason(world.summarize()) == "quality_gate_failed" and tail not in world.sent()


# ---- AC8 (REQ-C4-24): privacy, and the connections -------------------------------------------------------------------


def test_the_text_reaches_claude_the_cache_and_no_log_or_metric(
    db: Database, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_LOG", "debug")
    caplog.set_level(logging.DEBUG)
    plain = str.maketrans("0123456789", "abcdefghij")  # no digits: the number check would drop it
    body, text, dropped = canary("BODY", "summary"), *(canary("BODY", n).translate(plain) for n in ("made", "gone"))
    world = ask_world(db, {"d1": {"body": f"The boat {body} sails."}})
    world.claude.replies = [reply(f"You should support {dropped}."), reply(f"{text} sails.")]
    made = world.summarize()
    assert made.json()["data"]["summary"]["text"] == f"{text} sails." and body not in made.text
    assert world.claude.saw(body)
    product = [r for r in caplog.records if not r.name.startswith("httpx2")]
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in product)
    assert "summary of request" in logged
    stores = {body: {"document_texts", "search_text"}, text: {"summaries"}, dropped: set()}
    for word, allowed in stores.items():
        assert word not in logged and word not in METRICS.render(), word
        assert _holding(db, word) == allowed, word


def test_no_transaction_is_open_while_claude_is_called(db: Database) -> None:
    world = ask_world(db)
    world.claude.before_call = NoOpenTransaction(db.dsn)
    world.claude.replies = [COPY, GOOD]
    assert world.summarize().status_code == 200 and calls(world) == 2


def test_the_label_names_the_model_that_answered(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    """REQ-C4-32: not the configured one. Its row is no valid row for the configured model, so it is never a hit."""
    world = ask_world(db)
    events_sent = message(TEXT)
    events_sent[0]["message"]["model"] = "claude-opus-5-5-other"
    world.claude.replies = [stream(events_sent), GOOD]
    assert world.summarize().json()["data"]["summary"]["model"] == "claude-opus-5-5-other"
    assert any("ALERT summary-model" in r.getMessage() for r in caplog.records)
    assert world.summarize().json()["data"]["cache"] == "generated"


def test_budgets_are_reserved_for_each_generation(db: Database) -> None:
    """I-3: the second generation finds the budget spent by then, so the request fails and its unit comes back."""
    world = ask_world(db)
    world.claude.replies = [COPY, GOOD]
    run(seed_budgets(db.dsn))

    def spent() -> None:
        if world.claude.bodies():
            return
        if world.claude.calls:
            owner(db, "UPDATE spend_budgets SET cap_micro_usd = reserved_micro_usd WHERE budget = 'llm_day'")

    world.claude.before_call = spent
    assert_problem(world.summarize(), "llm-budget-exhausted", 503)
    assert calls(world) == 1 and rows(db) == {} and daily(world) == {} and leases(world) == 0
