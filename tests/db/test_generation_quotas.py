"""The quota steps of a generation and the zero budget over the API (M3.4 AC4, AC5; REQ-C4-19, REQ-B1-28; spec Part 06
§6.10, Part 08 §8.6, §8.7).

An Ask is a scripted turn on the fixture-only EP-06 of ``tests/db/test_metering.py``: the real admission chain, meter,
feature state and ``Claude`` on FakeClaude, around a handler that calls the primitives in EP-06's order
(``es/llm/ask.py``; the real route's own sequence is ``tests/db/test_ask_turn.py``'s)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from es.api.problems import ProblemError
from es.api.registry import Quota
from es.llm.builder import build
from es.llm.suspension import AlwaysAvailable, LlmSuspension, Suspension
from es.search.budget import BudgetConfig
from es.shell.admission import AdmissionContext
from es.shell.generation import admit_ask, generation_unit
from es.shell.metering import QuotaMeter
from tests.db.test_metering import (
    SUMMARY,
    World,
    age_counter,
    counters,
    events,
    metered_app,
    rebuilt,
    seam,
    world,
)
from tests.db.test_usage_quota_headers import quota
from tests.fakes.claude import FakeClaude
from tests.support.api import assert_problem, client, rest_registered
from tests.support.claude import SETTINGS, block, fitted, open_claude, seed_budgets, spend_rows
from tests.support.claude import send as send_claude
from tests.support.documents import plant_summary
from tests.support.shell import owner
from tests.support.summary import versions_in_force

_ = (world, seam)
ASK = "/v1/ask"


class Recording:
    """A feature state that says what it is told and notes each reading."""

    def __init__(self, state: Suspension | None = None) -> None:
        self.reads: list[str] = []
        self._state = state or Suspension("available")

    async def state(self, feature: Any) -> Suspension:
        self.reads.append(feature)
        return self._state


class Turn:
    """One scripted Ask: admission, then (unless it abstains) ``call_claude`` with the unit admission returned."""

    def __init__(self, w: World, suspension: LlmSuspension | None = None) -> None:
        self.w, self.fake = w, FakeClaude()
        self.suspension = suspension or AlwaysAvailable()
        self.abstain = False
        self.before_call: Callable[[], object] = lambda: None
        self.seen: list[tuple[str, int, int]] = []  # (step, search_daily, ask_daily) as stored

    def _note(self, step: str) -> None:
        stored = counters(self.w.db)
        a = self.w.account
        self.seen.append((step, stored.get((a, "search_daily"), 0), stored.get((a, "ask_daily"), 0)))

    async def run(self, ctx: AdmissionContext, meter: QuotaMeter) -> str:
        ctx.extras["metering_variant"] = "no_call"
        unit = await admit_ask(ctx, self.suspension)
        self._note("admitted")
        if self.abstain:
            return "abstained"
        self.before_call()
        ctx.extras["metering_variant"] = "called"
        request = fitted(build("ask", SETTINGS, [block(1)], question="When?"), 9_000)
        try:
            await send_claude(open_claude(self.w.db.dsn, self.fake), request, unit=unit)
        finally:
            self._note("called")
        return "answered"


def post(app: Any, key: str, path: str = ASK) -> Any:
    return client(app, key=key).post(path)


# ---- AC5 (REQ-C4-19): §6.10's order ----------------------------------------------------------------------------------


def test_a_turn_takes_search_daily_at_admission_and_ask_daily_only_for_the_call(world: World, seam: Any) -> None:
    """An answered turn: ``ask_daily`` is untouched at admission and taken by the call. One that abstains never takes
    it. Both headers name both quotas, the precheck's included."""
    app, script = seam
    turn = Turn(world)
    script["run"] = turn.run
    asyncio.run(seed_budgets(world.db.dsn))
    answered = post(app, world.keys[0])
    assert answered.status_code == 200, answered.text
    assert turn.seen == [("admitted", 1, 0), ("called", 1, 1)]
    assert quota(answered)["ask_daily"]["remaining"] == 2 and quota(answered)["search_daily"]["remaining"] == 499
    turn.abstain = True
    abstained = post(app, world.keys[0])
    assert abstained.status_code == 200 and turn.seen[-1] == ("admitted", 2, 1)
    assert quota(abstained)["ask_daily"]["remaining"] == 2
    a = world.account
    assert counters(world.db) == {(a, "search_daily"): 2, (a, "ask_daily"): 1} == rebuilt(world.db)
    assert [e["quota"] for e in events(world.db)] == ["ask_daily", "search_daily"]


def test_the_checks_refuse_in_order_and_give_back_what_was_taken(world: World, seam: Any) -> None:
    """``search_daily`` first, then the ``ask_daily`` precheck, then the feature state; each refusal leaves the counters
    as they were, writes no event and makes no call."""
    app, script = seam
    a, key = world.account, world.keys[0]
    resumes = datetime(2099, 1, 1, tzinfo=UTC)
    state = Recording(Suspension("suspended", resumes))
    turn = Turn(world, state)
    script["run"] = turn.run
    age_counter(world.db, a, "search_daily", 500)
    age_counter(world.db, a, "ask_daily", 3)
    assert assert_problem(post(app, key), "quota-exceeded")["quota"] == "search_daily"
    age_counter(world.db, a, "search_daily", 7)
    refused = post(app, key)
    body = assert_problem(refused, "quota-exceeded")
    assert body["quota"] == "ask_daily" and refused.headers["retry-after"] == str(body["retry_after"])
    assert quota(refused)["ask_daily"]["remaining"] == 0
    assert state.reads == []
    age_counter(world.db, a, "ask_daily", 2)
    body = assert_problem(post(app, key), "llm-budget-exhausted")
    assert body["quota_reset"] == "2099-01-01T00:00:00Z" and state.reads == ["ask"]
    assert abs(body["retry_after"] - (resumes - datetime.now(UTC)).total_seconds()) < 60
    assert counters(world.db) == {(a, "search_daily"): 7, (a, "ask_daily"): 2}
    assert events(world.db) == [] and turn.fake.calls == [] and turn.seen == []


def test_a_failed_reservation_gives_ask_daily_back(world: World, seam: Any) -> None:
    """The budget goes between admission and the call (another turn took it): 503, ``ask_daily`` and ``search_daily``
    given back once each, nothing sent."""
    app, script = seam
    turn = Turn(world)
    script["run"] = turn.run
    turn.before_call = lambda: owner(world.db, "UPDATE spend_budgets SET cap_micro_usd = 1000 WHERE budget = 'llm_day'")
    asyncio.run(seed_budgets(world.db.dsn))
    age_counter(world.db, world.account, "ask_daily", 1)
    assert_problem(post(app, world.keys[0]), "llm-budget-exhausted")
    assert turn.seen == [("admitted", 1, 1), ("called", 1, 1)]
    assert counters(world.db) == {(world.account, "ask_daily"): 1}
    assert turn.fake.calls == [] and asyncio.run(spend_rows(world.db.dsn)) == [] and events(world.db) == []


def test_the_last_unit_taken_by_another_turn_after_the_precheck_refuses_before_the_reservation(
    world: World, seam: Any
) -> None:
    """The precheck takes nothing, so two turns can pass it on one unit: the take decides, and the loser is a 429."""
    app, script = seam
    turn = Turn(world)
    script["run"] = turn.run
    turn.before_call = lambda: age_counter(world.db, world.account, "ask_daily", 3)
    asyncio.run(seed_budgets(world.db.dsn))
    age_counter(world.db, world.account, "ask_daily", 2)
    assert assert_problem(post(app, world.keys[0]), "quota-exceeded")["quota"] == "ask_daily"
    assert counters(world.db) == {(world.account, "ask_daily"): 3}
    assert turn.fake.calls == [] and asyncio.run(spend_rows(world.db.dsn)) == []


def test_two_keys_of_one_account_share_its_three_asks(world: World, seam: Any) -> None:
    """Q-55's 3 a day are the account's: the fourth turn is refused on either key, and another account has its own."""
    app, script = seam
    script["run"] = Turn(world).run
    asyncio.run(seed_budgets(world.db.dsn))
    first, second = world.keys
    assert [post(app, k).status_code for k in (first, second, first)] == [200] * 3
    for key in (second, first):
        assert assert_problem(post(app, key), "quota-exceeded")["quota"] == "ask_daily"
    assert counters(world.db)[(world.account, "ask_daily")] == 3
    assert post(app, world.other_key).status_code == 200


def test_a_generation_takes_summary_daily_once_and_the_accounts_eleventh_is_refused(world: World, seam: Any) -> None:
    """§6.8's order: the route takes the unit before it claims the cache row, and passes it on; ``call_claude`` takes no
    second one, and a reservation that fails gives the one back."""
    app, script = seam

    async def summarize(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        ctx.extras["metering_variant"] = "generated"
        unit = generation_unit(ctx, Quota.SUMMARY_DAILY)
        await unit.take()
        await send_claude(open_claude(world.db.dsn, FakeClaude()), unit=unit)
        return "generated"

    script["run"] = summarize
    asyncio.run(seed_budgets(world.db.dsn))
    age_counter(world.db, world.account, "summary_daily", 9)
    assert post(app, world.keys[0], SUMMARY).status_code == 200
    body = assert_problem(post(app, world.keys[1], SUMMARY), "quota-exceeded")
    assert body["quota"] == "summary_daily" and counters(world.db) == {(world.account, "summary_daily"): 10}
    age_counter(world.db, world.account, "summary_daily", 4)
    owner(world.db, "UPDATE spend_budgets SET cap_micro_usd = 1000 WHERE budget = 'llm_day'")
    assert_problem(post(app, world.keys[0], SUMMARY), "llm-budget-exhausted")
    assert counters(world.db) == {(world.account, "summary_daily"): 4}


def test_a_unit_given_back_after_the_settlement_is_refunded_once(world: World, seam: Any) -> None:
    """A turn cut at its deadline may still be unwinding when its 503 settles (M3.6): step 13 has refunded the unit."""
    app, script = seam
    late: list[Any] = []

    async def cut(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        late.append(await admit_ask(ctx, AlwaysAvailable()))
        await late[0].take()
        raise ProblemError("service-unavailable", "Synthetic.", retry_after=5)

    script["run"] = cut
    age_counter(world.db, world.account, "ask_daily", 1)
    assert_problem(post(app, world.keys[0]), "service-unavailable")
    assert counters(world.db)[(world.account, "ask_daily")] == 1
    asyncio.run(late[0].refund())
    assert counters(world.db)[(world.account, "ask_daily")] == 1


def test_a_generation_outside_metering_is_a_bug_not_a_free_call() -> None:
    ctx = AdmissionContext("0" * 32, "POST", ASK, b"", {})
    with pytest.raises(RuntimeError, match="built with metering"):
        generation_unit(ctx, Quota.ASK_DAILY)


# ---- AC4 (REQ-B1-28): the whole API at a zero LLM budget ------------------------------------------------------------


def _served(w: World) -> dict[str, Any]:
    """Every other registry entry's answer, later pages included: status, notices and what it holds (not its
    cursors, ids of the call or the time). EP-05's is a cached summary: a generation needs the budget
    (``test_summary_endpoint.py`` has its 503)."""
    params: dict[int, dict[str, Any]] = {
        1: {"q": "harbor ferry schedule", "first": 3}, 3: {"ids": f"doc_{w.docs['a1']}"}, 4: {"first": 3},
    }  # fmt: skip
    found: dict[str, Any] = {}

    def keep(name: str, response: Any) -> None:
        body = response.json()
        ids = [e["node"].get("document_id") or e["node"].get("source_id") for e in body.get("edges", [])]
        notices = [(n["code"], n.get("details")) for n in body.get("notices", [])]
        found[name] = (response.status_code, ids, notices, "its counters" if name == "EP-15" else body.get("data"))

    for entry in rest_registered():  # EP-18's tools are these entries' twins (M4a.5)
        if entry.endpoint_id == 6:  # the one that needs the budget: tests/db/test_ask_turn.py has its 503
            continue
        owner(w.db, "DELETE FROM rate_limits")  # every entry with the whole burst
        path = entry.path.replace("{document_id}", f"doc_{w.docs['a0']}")
        if entry.endpoint_id == 5:
            keep(entry.ep_id, client(w.app, key=w.keys[0]).post(path))
            continue
        if entry.endpoint_id in (8, 9, 10, 11, 12, 13, 14):  # monitors make no LLM call (tests/db/test_monitors_api.py)
            continue
        assert entry.method == "GET", f"{entry.ep_id}: add its request"
        given = params.get(entry.endpoint_id, {})
        first = w.get(path, **given)
        keep(entry.ep_id, first)
        if len(entry.metering) > 1:
            keep(f"{entry.ep_id} later", w.get(path, **given, after=first.json()["page_info"]["end_cursor"]))
    return found


def test_every_endpoint_answers_the_same_with_the_llm_budget_at_zero(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole service configured with ``llm_month`` 0: each endpoint but Ask answers as it does with the shipped
    budget, a first page still reranked, and only EP-15's ``llm_features`` changes."""
    good = versions_in_force(world.db)
    with world.db.connect() as conn:
        plant_summary(conn, world.docs["a0"], versions=good)
    before = _served(world)
    assert {status for status, *_ in before.values()} == {200}
    zero = replace(BudgetConfig.from_quotas(), llm_month=0)
    monkeypatch.setattr(BudgetConfig, "from_quotas", classmethod(lambda cls, quotas=None: zero))
    owner(world.db, "DELETE FROM spend_budgets")
    app, _meter = metered_app(world.db)
    fake = FakeClaude()
    claude = open_claude(world.db.dsn, fake, {"llm_month": 0})
    app.state.es.services.llm_suspension = claude.suspension
    off = replace(world, app=app)
    assert _served(off) == before
    features = off.get("/v1/usage").json()["data"]["llm_features"]
    assert {name: f["status"] for name, f in features.items()} == {"ask": "suspended", "summary": "suspended"}
    assert features["ask"]["resumes_at"] == features["summary"]["resumes_at"] is not None
    with pytest.raises(ProblemError) as refused:
        asyncio.run(send_claude(claude))
    assert refused.value.spec.slug == "llm-budget-exhausted" and fake.calls == []
