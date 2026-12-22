"""The four API notice codes on success envelopes (M4b.3; REQ-C6-30, Part 08 §8.8; Part 01 §1.6.3).

Each code appears at most once on a success, none on a refusal; ``terms-update`` stops once the account accepted the
pending version and once that version is in force; MCP passes the codes through (structured content and its
``Notice [code]`` lines, Part 07 §7.11). Every REST response is checked against the application's own OpenAPI document
(``tests.support.api.client``).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from es.api.problems import ProblemError
from es.clock import FakeClock
from es.shell.admission import AdmissionContext
from es.shell.notices import PolicyCache, PolicyValues
from es.shell.terms import Versions
from tests.support.api import (
    FIXTURE_KEY,
    NOW,
    FixtureKeyStore,
    assert_problem,
    client,
    db_app,
)
from tests.support.mcp import call_tool

DOC_URL = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"
CODES = ("credential-rotating", "credential-expiring", "terms-update", "service-notice")
NEXT_AT = NOW + timedelta(days=30)
TERMS = Versions("2026-01-01", "2026-01-01", "2027-01-02", NEXT_AT)


class FixedPolicy(PolicyCache):
    """``PolicyCache`` with its values given (no database)."""

    def __init__(self, values: PolicyValues) -> None:
        self._fixed = values

    async def values(self) -> PolicyValues:
        return self._fixed


def every_code(tos_version: str = "2026-01-01") -> FixtureKeyStore:
    store = FixtureKeyStore()
    store.add(
        FIXTURE_KEY, status="rotating", grace_until=NOW + timedelta(days=2), successor_prefix="es_live_abcd",
        expires_at=NOW + timedelta(days=6), tos_version=tos_version,
    )  # fmt: skip
    return store


def codes(body: dict[str, Any]) -> list[str]:
    return [n["code"] for n in body.get("notices") or ()]


POLICY = PolicyValues(TERMS, "Scheduled maintenance at 02:00 UTC.")


def test_each_code_appears_once_on_a_success(db: Any) -> None:
    c = client(db_app(db.dsn, keys=every_code(), policy=FixedPolicy(POLICY)))
    first, second = c.get(DOC_URL), c.get(DOC_URL)
    for response in (first, second):
        assert response.status_code == 200, response.text
        assert sorted(codes(response.json())) == sorted(CODES)
    notices = {n["code"]: n for n in first.json()["notices"]}
    assert notices["credential-rotating"]["details"] == {
        "grace_until": "2026-12-05T12:00:00Z",
        "successor_prefix": "es_live_abcd",
    }
    assert notices["credential-expiring"]["details"] == {"expires_at": "2026-12-09T12:00:00Z"}
    terms = notices["terms-update"]["details"]
    assert terms["version"] == "2027-01-02" and terms["url"].endswith("/legal/terms/2027-01-02")
    assert notices["service-notice"]["message"] == "Scheduled maintenance at 02:00 UTC."


async def _refused(ctx: AdmissionContext) -> None:  # step 9, after the notices hook ran
    raise ProblemError("rate-limited", "Rate.", retry_after=7, extensions={"quota": "rate_minute"})


def test_a_refusal_carries_none(db: Any) -> None:
    c = client(db_app(db.dsn, keys=every_code(), policy=FixedPolicy(POLICY), api_rate=_refused))
    body = assert_problem(c.get(DOC_URL), "rate-limited")
    assert "notices" not in body and "Notice" not in str(body)


def test_no_code_without_its_condition(db: Any) -> None:
    far = FixtureKeyStore()
    far.add(FIXTURE_KEY, expires_at=NOW + timedelta(days=8))
    response = client(db_app(db.dsn, keys=far, policy=FixedPolicy(PolicyValues()))).get(DOC_URL)
    assert response.status_code == 200 and codes(response.json()) == []


def test_terms_update_stops_once_accepted_and_once_in_force(db: Any) -> None:
    accepted = client(db_app(db.dsn, keys=every_code("2027-01-02"), policy=FixedPolicy(POLICY))).get(DOC_URL)
    assert accepted.status_code == 200 and "terms-update" not in codes(accepted.json())
    plain = FixtureKeyStore()
    plain.add(FIXTURE_KEY, tos_version="2026-01-01")
    later = client(db_app(db.dsn, keys=plain, policy=FixedPolicy(POLICY), clock=FakeClock(NEXT_AT))).get(DOC_URL)
    assert later.status_code == 200 and codes(later.json()) == ["service-notice"]
    before = client(db_app(db.dsn, keys=plain, policy=FixedPolicy(POLICY))).get(DOC_URL)
    assert codes(before.json()) == ["terms-update", "service-notice"]


def test_mcp_passes_the_codes_through(db: Any) -> None:
    app = db_app(db.dsn, keys=every_code(), policy=FixedPolicy(POLICY))
    result = call_tool(app, FIXTURE_KEY, "get_document", {"document_id": "doc_01900000-0000-7000-8000-000000000000"})
    assert not result.is_error, result
    assert result.structured_content is not None
    assert sorted(codes(result.structured_content)) == sorted(CODES)
    text = "\n".join(block.text for block in result.content if hasattr(block, "text"))
    for code in CODES:
        assert text.count(f"Notice [{code}]") == 1, code
