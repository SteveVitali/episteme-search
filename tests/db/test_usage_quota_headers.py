"""EP-15 and ``Episteme-Quota`` against Postgres (M3.2 AC1, AC2, AC3, AC6; REQ-B1-33, REQ-B1-35, REQ-C6-23;
discharged: REQ-B1-03's and REQ-B1-44's EP-15 rows; spec Part 01 §1.13.2, §1.13.3, Part 08 §8.7).

The application is built as ``production_app`` builds it (``tests/db/test_metering.py``'s world: keys minted by the
product, step 9 and steps 11 and 13 on ``es_api`` connections, a synthetic corpus). Every header is read by an RFC 9651
parser written apart from the product's builder (``tests/support/structured_fields.py``). The ``ask_daily`` and
``summary_daily`` spend legs close with their endpoints (M3.5, M3.7), ``monitors_active``'s with M4a.1.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from es.api.registry import REGISTRY
from es.llm.suspension import Suspension
from tests.db.test_metering import (
    World,
    _with,
    age_counter,
    counters,
    doc_url,
    metered_app,
    today,
    world,
)
from tests.support.api import assert_problem, client
from tests.support.shell import owner, quotas_with
from tests.support.structured_fields import parse_list

_ = world


def quota(response: Any) -> dict[str, dict[str, int]]:
    """The response's ``Episteme-Quota`` parsed: quota name → its parameters; every member a Token with the three
    Integer parameters."""
    found: dict[str, dict[str, int]] = {}
    for item in parse_list(response.headers["episteme-quota"]):
        kind, name = item.value
        assert kind == "token" and set(item.params) == {"limit", "remaining", "reset"}, item
        assert all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in item.params.values()), item
        found[name] = item.params
    assert next(iter(found)) == "rate_minute"
    return found


def usage(w: World, key: str | None = None) -> dict[str, dict[str, Any]]:
    response = w.get("/v1/usage", key)
    assert response.status_code == 200, response.text
    return {row["quota"]: row for row in response.json()["data"]["quotas"]}


def seconds_to_midnight(w: World) -> float:
    row = owner(w.db, "SELECT extract(epoch FROM date_trunc('day', now(), 'UTC') + interval '1 day' - now())")
    return float(row[0][0])


# ---- AC1 (REQ-B1-33): EP-15 agrees with enforcement and the headers -------------------------------------------------


def test_ep15_reports_the_counters_enforcement_uses_and_no_dollars_or_identity(world: World) -> None:
    """Spend ``search_daily`` (a reranked first page: ``rerank_daily`` too), ``read_daily`` (a later page, a document,
    the sources): EP-15's ``used`` and ``remaining`` equal today's counters and the last header of each quota;
    ``ask_daily`` and ``summary_daily`` are listed at 3 and 10 with ``used`` 0; ``monitors_active`` is a count with no
    window; ``rate_minute`` and ``rerank_daily`` are not listed. The body holds no dollar figure, login or email."""
    w, a = world, world.account
    page = w.search(first=5)
    later = w.search(first=5, after=page.json()["page_info"]["end_cursor"])
    read = w.get(doc_url(w.docs["a0"]))
    sources = w.get("/v1/sources")
    assert counters(w.db) == {(a, "search_daily"): 1, (a, "read_daily"): 3, (a, "rerank_daily"): 1}
    rows = usage(w)
    assert list(rows) == ["search_daily", "read_daily", "summary_daily", "ask_daily", "monitors_active"]
    resets = (today(w.db) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert rows["search_daily"] == {"quota": "search_daily", "limit": 500, "used": 1, "remaining": 499,
                                    "window": "day", "resets_at": resets}  # fmt: skip
    expected = {"quota": "read_daily", "limit": 5000, "used": 3, "remaining": 4997, "window": "day"}
    assert rows["read_daily"] == expected | {"resets_at": resets}
    assert rows["ask_daily"] == {"quota": "ask_daily", "limit": 3, "used": 0, "remaining": 3, "window": "day",
                                 "resets_at": resets}  # fmt: skip
    assert rows["summary_daily"]["limit"] == 10 and rows["summary_daily"]["used"] == 0
    assert rows["monitors_active"] == {"quota": "monitors_active", "limit": 3, "used": 0, "remaining": 3,
                                       "window": "none", "resets_at": None}  # fmt: skip
    assert quota(page)["search_daily"]["remaining"] == rows["search_daily"]["remaining"]
    assert quota(sources)["read_daily"]["remaining"] == rows["read_daily"]["remaining"]
    assert [quota(r)["read_daily"]["remaining"] for r in (later, read, sources)] == [4999, 4998, 4997]
    body = w.get("/v1/usage").json()
    assert body["data"]["account_id"] == f"acc_{a}" and body["data"]["plan"] == "free"
    assert body["data"]["key"]["display_prefix"] == w.keys[0][:12] and body["data"]["key"]["status"] == "active"
    resumes = datetime(2026, 12, 16, tzinfo=UTC)  # the provider's answer passes through (M3.4 owns its content)
    w.app.state.es.services.llm_suspension = _Suspended(resumes)
    assert w.get("/v1/usage").json()["data"]["llm_features"] == {
        "ask": {"status": "suspended", "resumes_at": "2026-12-16T00:00:00Z"},
        "summary": {"status": "available", "resumes_at": None},
    }

    def names(node: Any) -> set[str]:
        if isinstance(node, dict):
            return set(node) | {n for v in node.values() for n in names(v)}
        return {n for v in node for n in names(v)} if isinstance(node, list) else set()

    forbidden = ("usd", "dollar", "cost", "price", "spend", "login", "email", "github")
    assert not [n for n in names(body) if any(f in n.lower() for f in forbidden)]
    assert "fixture-3101" not in w.get("/v1/usage").text  # the account's GitHub login (tests/support/shell.py)


def test_the_429_threshold_agrees_with_ep15_and_the_header(world: World) -> None:
    """At one unit below the limit, the last search is served with ``remaining`` 0 in its header and in EP-15; the next
    is 429 ``quota-exceeded`` whose header also shows 0 left, and EP-15 still reads the limit as used. EP-15 itself
    charges only ``rate_minute``, so checking usage never uses up a daily quota."""
    w, a = world, world.account
    age_counter(w.db, a, "search_daily", 499)
    last = w.search(retrieval="lexical")
    assert last.status_code == 200 and quota(last)["search_daily"]["remaining"] == 0
    assert usage(w)["search_daily"]["remaining"] == 0
    refused = w.search(retrieval="lexical")
    assert_problem(refused, "quota-exceeded")
    assert quota(refused)["search_daily"] == {"limit": 500, "remaining": 0,
                                              "reset": quota(refused)["search_daily"]["reset"]}  # fmt: skip
    for _ in range(3):
        assert usage(w)["search_daily"]["used"] == 500
    assert counters(w.db)[(a, "search_daily")] == 500


def test_rerank_daily_is_in_the_header_only_when_it_bites(world: World) -> None:
    """S-14: a reranked first page within the allowance does not name ``rerank_daily``; the 251st is served in fused
    order and its header names it with 0 left; EP-15 never lists it."""
    w = world
    assert "rerank_daily" not in quota(w.search(first=5))
    age_counter(w.db, w.account, "rerank_daily", 250)
    bitten = w.search(first=5)
    assert bitten.status_code == 200 and quota(bitten)["rerank_daily"]["remaining"] == 0
    assert quota(bitten)["rerank_daily"]["limit"] == 250
    assert "rerank_daily" not in usage(w)


# ---- AC2 (REQ-B1-35): every metered response class carries a valid header that agrees with EP-15 ---------------------


def test_every_metered_response_class_carries_a_valid_header_that_agrees_with_ep15(world: World, tmp_path: Any) -> None:
    """The header parses as an RFC 9651 List on EP-01 (first and later page), EP-02, EP-03, EP-04 (first and later
    page), EP-07, EP-15, a 404 after step 9, a 429 ``quota-exceeded`` and a 429 ``rate-limited``. It names
    ``rate_minute`` first, then each daily quota the request touched (none on EP-15), each ``reset`` the seconds to the
    next 00:00Z. A request refused before step 9 (401, 403) and a public endpoint carry none."""
    # A burst above free's 10, so the dozen calls below never meet rate_minute; its own refusal is the last check.
    roomy, _ = metered_app(world.db, quotas=quotas_with(tmp_path, rate_minute=600, rate_burst=100))
    w = World(world.db, roomy, world.account, world.keys, world.docs, world.rerank, world.other_account,
              world.other_key)  # fmt: skip
    page = w.search(first=3)
    sim = w.get(doc_url(w.docs["a0"], "/similar"), first=2)
    responses = {
        "EP-01 first": (page, "search_daily"),
        "EP-01 later": (w.search(first=3, after=page.json()["page_info"]["end_cursor"]), "read_daily"),
        "EP-02": (w.get(doc_url(w.docs["a1"])), "read_daily"),
        "EP-03": (w.get("/v1/documents", ids=f"doc_{w.docs['a2']}"), "read_daily"),
        "EP-04 first": (sim, "search_daily"),
        "EP-04 later": (
            w.get(doc_url(w.docs["a0"], "/similar"), first=2, after=sim.json()["page_info"]["end_cursor"]),
            "read_daily",
        ),
        "EP-07": (w.get("/v1/sources"), "read_daily"),
        "404": (w.get("/v1/documents/doc_01900000-0000-7000-8000-00000000dead"), "read_daily"),
        "EP-15": (w.get("/v1/usage"), None),
    }
    to_midnight = seconds_to_midnight(w)
    for name, (response, touched) in responses.items():
        parsed = quota(response)
        assert set(parsed) == {"rate_minute", *([touched] if touched else [])}, name
        if touched:
            assert abs(parsed[touched]["reset"] - to_midnight) <= 5, name
    served = [r for name, (r, _) in responses.items() if name != "404"]  # the 404 was refunded (below)
    last = {q: parsed for r in served for q, parsed in quota(r).items() if q != "rate_minute"}
    rows = usage(w)
    assert {q: v["remaining"] for q, v in last.items()} == {q: rows[q]["remaining"] for q in last}
    assert quota(responses["404"][0])["read_daily"]["remaining"] == rows["read_daily"]["remaining"] - 1  # O1
    age_counter(w.db, w.account, "read_daily", 5000)
    exhausted = w.get("/v1/sources")
    assert_problem(exhausted, "quota-exceeded")
    assert quota(exhausted)["read_daily"]["remaining"] == 0
    rate_app, _ = metered_app(w.db, quotas=quotas_with(tmp_path, rate_minute=1, rate_burst=1))
    rate = client(rate_app, key=w.other_key)
    assert rate.get("/v1/sources").status_code == 200
    limited = rate.get("/v1/sources")
    assert_problem(limited, "rate-limited")
    assert list(quota(limited)) == ["rate_minute"]
    assert quota(limited)["rate_minute"] | {"reset": 0} == {"limit": 1, "remaining": 0, "reset": 0}
    assert 1 <= quota(limited)["rate_minute"]["reset"] <= 60
    assert "episteme-quota" not in client(w.app, key=None).get("/v1/sources").headers  # 401 before step 9
    assert "episteme-quota" not in client(w.app, key=None).get("/v1/versions").headers  # public


# ---- AC3 (REQ-C6-23): rate_minute from the GCRA state across a burst; EP-15 = the last header; a refund -------------


def test_rate_minute_follows_the_gcra_state_across_a_burst(world: World, tmp_path: Any) -> None:
    """``remaining`` and ``reset`` come from the ``tat`` step 9 returned (§8.7): with T = 10 s and a burst of 5 (6 a
    minute), five calls in a burst read 4, 3, 2, 1, 0 left and ``reset`` about k times 10 s; the sixth is 429 with 0
    left. The
    ``limit`` is the sustained rate, 6."""
    app, _ = metered_app(world.db, quotas=quotas_with(tmp_path, rate_minute=6, rate_burst=5))
    burst = client(app, key=world.keys[0])
    seen = [quota(burst.get("/v1/sources"))["rate_minute"] for _ in range(5)]
    assert [s["remaining"] for s in seen] == [4, 3, 2, 1, 0] and {s["limit"] for s in seen} == {6}
    for k, s in enumerate(seen, start=1):
        assert 10 * k - 10 < s["reset"] <= 10 * k
    refused = burst.get("/v1/sources")
    assert_problem(refused, "rate-limited")
    assert quota(refused)["rate_minute"]["remaining"] == 0
    assert quota(refused)["rate_minute"]["reset"] >= int(refused.headers["retry-after"])


def test_on_free_the_burst_reads_at_most_nine_left_and_ep15_equals_the_last_header(world: World) -> None:
    """§8.7: ``rate_minute``'s ``remaining`` describes the burst, so on ``free`` (60 a minute, burst 10) it is at most 9
    after a call. After a burst of reads and searches, EP-15's daily quotas equal the last header of each."""
    w = world
    headers = [quota(w.get("/v1/sources")) for _ in range(3)] + [quota(w.search(retrieval="lexical"))]
    assert all(h["rate_minute"]["limit"] == 60 and h["rate_minute"]["remaining"] <= 9 for h in headers)
    rows = usage(w)
    assert headers[-2]["read_daily"]["remaining"] == rows["read_daily"]["remaining"] == 4997
    assert headers[-1]["search_daily"]["remaining"] == rows["search_daily"]["remaining"] == 499


def test_a_refunded_calls_header_shows_the_counter_after_admission_and_ep15_the_refund(world: World) -> None:
    """§8.7 (O1): a call refunded by settlement (a handler failing after step 11) shows in its header the counter after
    its admission; EP-15 shows the refunded value."""
    w = world
    assert w.get("/v1/sources").status_code == 200

    async def boom(ctx: Any) -> Any:
        raise RuntimeError("handler failed")

    app, _ = metered_app(w.db, registry=tuple(e if e.endpoint_id != 7 else _with(e, handler=boom) for e in REGISTRY))
    failed = client(app, key=w.keys[0]).get("/v1/sources")
    assert_problem(failed, "internal")
    assert quota(failed)["read_daily"]["remaining"] == 5000 - 2  # admitted as the second unit
    assert usage(w)["read_daily"] == usage(w)["read_daily"] | {"used": 1, "remaining": 4999}


# ---- AC6: REQ-B1-03 and REQ-B1-44 on EP-15 (discharged) --------------------------------------------------------------


@pytest.mark.parametrize(
    ("scopes", "slug"),
    [
        (["read:usage"], None),
        (
            ["read:documents", "summarize:documents", "ask:query", "read:monitors", "write:monitors"],
            "insufficient-scope",
        ),
    ],
)
def test_ep15_needs_read_usage_and_refuses_a_suspended_account(
    world: World, scopes: list[str], slug: str | None
) -> None:
    """REQ-B1-03's EP-15 row (a key with only ``read:usage`` is served; one with every other scope is 403
    ``insufficient-scope`` naming ``read:usage``) and REQ-B1-44's (a suspended account is 403 ``account-suspended``)."""
    w = world
    owner(w.db, "UPDATE api_keys SET scopes = %s WHERE display_prefix = %s", [scopes, w.keys[1][:12]])
    response = w.get("/v1/usage", w.keys[1])
    if slug is None:
        assert response.status_code == 200 and response.json()["data"]["key"]["scopes"] == ["read:usage"]
    else:
        assert assert_problem(response, slug)["required_scope"] == "read:usage"
    owner(w.db, "UPDATE accounts SET status = 'suspended' WHERE account_id = %s", [w.other_account])
    assert_problem(w.get("/v1/usage", w.other_key), "account-suspended")
    assert math.isfinite(seconds_to_midnight(w))


class _Suspended:
    """A suspension provider that suspends Ask only (Part 06 §6.10's order: Ask suspends before summaries)."""

    def __init__(self, resumes_at: datetime) -> None:
        self.resumes_at = resumes_at

    async def state(self, feature: str) -> Suspension:
        return Suspension("suspended", self.resumes_at) if feature == "ask" else Suspension("available")
