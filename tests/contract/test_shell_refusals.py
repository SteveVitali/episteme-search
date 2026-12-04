"""§11.5.1 row 2 for M1.2b's refusals: the 400 of a credential in the URL, the 403 of plain HTTP and the 429s of the
per-IP layers and of ``api_rate`` validate against the application's own OpenAPI document (the shared Problem), on
every registered endpoint and on the fixture document read. ``client()``'s response hook does the validation.
"""

from __future__ import annotations

import pytest

from es.api.problems import ProblemError
from es.api.registry import EndpointEntry
from es.shell.admission import AdmissionContext
from tests.support.api import FIXTURE_KEY, assert_problem, client, fixture_app, registered, url

V4 = "81.2.69.160"
DOC_URL = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"


@pytest.mark.parametrize("entry", registered(), ids=lambda e: e.ep_id)
def test_a_credential_in_the_url_and_plain_http_answer_problems_inside_the_contract(entry: EndpointEntry) -> None:
    secure = client(fixture_app(registry=registered()), address=V4, scheme="https")
    body = assert_problem(secure.request(entry.method, url(entry), params={"key": FIXTURE_KEY}), "invalid-request")
    assert FIXTURE_KEY not in str(body)
    plain = client(fixture_app(registry=registered()), address=V4, scheme="http")
    assert_problem(plain.request(entry.method, url(entry)), "invalid-request", 403)


def test_the_per_ip_429_answers_a_problem_inside_the_contract() -> None:
    c = client(fixture_app(), key=None, address=V4, scheme="https")
    responses = [c.get("/v1/versions") for _ in range(61)]
    body = assert_problem(responses[-1], "rate-limited")
    assert body["retry_after"] == int(responses[-1].headers["retry-after"]) and "quota" not in body


def test_the_api_rate_429_answers_a_problem_inside_the_contract() -> None:
    async def refused(ctx: AdmissionContext) -> None:  # step 9's refusal, as ApiRate raises it
        raise ProblemError("rate-limited", "Rate.", retry_after=7, extensions={"quota": "rate_minute"})

    body = assert_problem(
        client(fixture_app(api_rate=refused), address=V4, scheme="https").get(DOC_URL), "rate-limited"
    )
    assert body["quota"] == "rate_minute" and body["retry_after"] == 7
