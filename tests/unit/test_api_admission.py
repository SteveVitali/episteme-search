"""The admission order of spec Part 08 §8.6 as hook points (M1.1a's chain; REQ-B1-12's step 2 and 8 are built here)."""

from __future__ import annotations

import logging
from typing import Any

import psycopg
import pytest

from es.shell.admission import AdmissionChain, AdmissionContext, Step
from tests.support.api import assert_problem, client, fixture_app

DOC_URL = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"


def _recording_chain(trail: list[int]) -> AdmissionChain:
    chain = AdmissionChain()
    for step in Step:
        if step not in (Step.HOST_FIREWALL, Step.HANDLER):

            async def hook(ctx: AdmissionContext, number: int = step.value) -> None:
                trail.append(number)

            chain.install(step, hook)
    return chain


def test_an_authenticated_request_runs_every_step_in_order() -> None:
    trail: list[int] = []
    response = client(fixture_app(chain=_recording_chain(trail))).get(DOC_URL)
    assert response.status_code == 200
    assert trail == [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13]


def test_a_public_request_skips_the_authenticated_steps() -> None:
    trail: list[int] = []
    assert client(fixture_app(chain=_recording_chain(trail))).get("/v1/versions").status_code == 200
    assert trail == [2, 3, 8]  # step 3 (per-IP) still applies to EP-16 and EP-17 (§1.4.6)


def test_a_refusal_charges_nothing_later_in_the_chain() -> None:
    trail: list[int] = []
    chain = _recording_chain(trail)

    async def no_key(ctx: AdmissionContext) -> None:
        from es.api.problems import ProblemError

        raise ProblemError("unauthenticated", "A key is required.")

    chain.install(Step.BEARER, no_key)
    response = client(fixture_app(chain=chain)).get(DOC_URL)
    assert_problem(response, "unauthenticated")
    assert trail == [2, 3, 4, 13]  # settlement still sees the refusal (it refunds; M3.1)


def test_a_step_2_refusal_is_held_through_step_3_and_nothing_later_runs() -> None:
    """M1.2b: step 3 (the per-IP layers, then a detected leak's revocation) runs after a step-2 refusal too, so every
    request meets L1b and L2 and a spent 4xx budget answers 429 first (§8.4, §8.5; ADR-014); nothing later runs."""
    trail: list[int] = []
    response = client(fixture_app(chain=_recording_chain(trail))).delete(DOC_URL)
    assert_problem(response, "method-not-allowed")
    assert trail == [2, 3]


@pytest.mark.parametrize("step", [Step.KEY, Step.API_RATE, Step.IDEMPOTENCY, Step.DAILY_QUOTA])
def test_a_database_error_in_a_database_step_is_503_and_the_handler_does_not_run(step: Step) -> None:
    chain = AdmissionChain()
    ran: list[int] = []

    async def down(ctx: AdmissionContext) -> None:
        raise psycopg.errors.UniqueViolation("not a connection error, still a database error")

    async def later(ctx: AdmissionContext) -> None:
        ran.append(Step.DAILY_QUOTA)

    chain.install(step, down)
    if step != Step.DAILY_QUOTA:
        chain.install(Step.DAILY_QUOTA, later)
    app = _counting_app(chain)
    response = client(app).get(DOC_URL)
    body = assert_problem(response, "service-unavailable")
    assert body["retry_after"] == int(response.headers["retry-after"])
    assert "not a connection error" not in response.text
    assert ran == [] and app.state.handled == []  # nothing later ran, the handler included


def test_a_database_outage_anywhere_is_503_and_any_other_database_error_outside_those_steps_is_internal() -> None:
    chain = AdmissionChain()

    async def outage(ctx: AdmissionContext) -> None:
        raise psycopg.OperationalError("connection refused")

    chain.install(Step.SCOPE, outage)
    assert_problem(client(fixture_app(chain=chain)).get(DOC_URL), "service-unavailable")

    other = AdmissionChain()

    async def constraint(ctx: AdmissionContext) -> None:
        raise psycopg.errors.UniqueViolation("duplicate")

    other.install(Step.SCOPE, constraint)
    assert_problem(client(fixture_app(chain=other)).get(DOC_URL), "internal")


def _counting_app(chain: AdmissionChain) -> Any:
    """The fixture app whose document handler records each call in ``app.state.handled``."""
    from dataclasses import replace

    from tests.support.api import _doc, fixture_entries

    handled: list[str] = []

    async def counting(ctx: AdmissionContext) -> Any:
        handled.append(ctx.request_id)
        return await _doc(ctx)

    entries = list(fixture_entries())
    entries[2] = replace(entries[2], handler=counting)
    app = fixture_app(chain=chain, registry=tuple(entries))
    app.state.handled = handled
    return app


def test_a_handler_database_outage_is_503() -> None:
    from dataclasses import replace

    from tests.support.api import fixture_entries

    async def pool_down(ctx: AdmissionContext) -> Any:
        raise psycopg.OperationalError("couldn't get a connection after 30.00 sec")

    entries = list(fixture_entries())
    entries[2] = replace(entries[2], handler=pool_down)
    assert_problem(client(fixture_app(registry=tuple(entries))).get(DOC_URL), "service-unavailable")


def test_a_hook_installed_first_runs_before_the_routing_checks() -> None:
    seen: list[str] = []
    chain = AdmissionChain()

    async def credential_in_url(ctx: AdmissionContext) -> None:
        seen.append(ctx.raw_query.decode())

    app = fixture_app(chain=chain)  # step 2's routing checks are installed by create_app
    chain.install(Step.TRANSPORT, credential_in_url, first=True)
    response = client(app).get("/v1/nope?q=x")  # unknown path: 404, but the hook ran first
    assert_problem(response, "not-found")
    assert seen == ["q=x"]  # M1.2b's own detection (a credential in the URL) is tests/db/test_leaks.py


def test_settlement_fails_open(caplog: pytest.LogCaptureFixture) -> None:
    chain = AdmissionChain()

    async def broken(ctx: AdmissionContext) -> None:
        raise RuntimeError("ledger down")

    chain.install(Step.SETTLEMENT, broken)
    with caplog.at_level(logging.ERROR, logger="es.api"):
        response = client(fixture_app(chain=chain)).get(DOC_URL)
    assert response.status_code == 200
    assert any(r.getMessage() == "ALERT usage-write-failed" for r in caplog.records)  # §8.6 event, §8.12 alert


@pytest.mark.parametrize("step", [Step.HOST_FIREWALL, Step.HANDLER])
def test_the_firewall_and_handler_steps_take_no_hook(step: Step) -> None:
    async def hook(ctx: Any) -> None:
        return None

    with pytest.raises(ValueError, match="takes no application hook"):
        AdmissionChain().install(step, hook)


def test_the_chain_names_section_8_6s_thirteen_steps() -> None:
    assert [s.value for s in Step] == list(range(1, 14))
    chain = AdmissionChain()
    assert all(chain.hooks(s) == () for s in Step)  # empty hook points until their tickets fill them
