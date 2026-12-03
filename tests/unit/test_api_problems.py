"""The problem registry (spec Part 01 §1.7; REQ-B1-05, REQ-A3-20). Its reviewed snapshot (§11.5.1 row 5) is in
``tests/contract/test_registry_snapshots.py``."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import pytest

from es.api.envelope import NOTICE_CODES
from es.api.problems import PROBLEM_TYPE_PREFIX, PROBLEMS, ProblemError, invalid_request, render_problem
from tests.support.api import PROBLEM_SCHEMA

ROOT = Path(__file__).resolve().parents[2]
SPEC = (ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")


def _section(start: str, end: str) -> str:
    return SPEC[SPEC.index(start) : SPEC.index(end, SPEC.index(start))]


def _reserved(label: str) -> list[str]:
    """Appendix D.2's row ``label``: its backticked strings, in order."""
    row = next(line for line in _section("### D.2 Reserved strings", "## Appendix E").splitlines() if label in line)
    return re.findall(r"`([^`]+)`", row.split("|")[2])


def test_the_slugs_and_codes_are_appendix_d2s_and_the_statuses_section_1_7s() -> None:
    assert list(PROBLEMS) == _reserved("Problem slugs (24)")
    assert list(NOTICE_CODES) == _reserved("Notice codes (14)")
    table = _section("## 1.7 Problem registry", "## 1.8 Idempotency")
    rows = dict(re.findall(r"^\| `([a-z-]+)` \| (\d{3}) \|", table, re.MULTILINE))
    assert {s: p.status for s, p in PROBLEMS.items()} == {s: int(v) for s, v in rows.items()}


def test_render_carries_section_1_7s_members_and_validates() -> None:
    error = ProblemError("quota-exceeded", "The daily quota is used up.", retry_after=60,
                         extensions={"quota": "ask_daily", "quota_reset": "2026-12-04T00:00:00Z"})  # fmt: skip
    body = render_problem(error, instance="/v1/ask", request_id="a" * 32, api_version="2026-12-03")
    jsonschema.Draft202012Validator(PROBLEM_SCHEMA).validate(body)
    assert body["type"] == PROBLEM_TYPE_PREFIX + "quota-exceeded"
    assert (body["status"], body["instance"], body["retry_after"]) == (429, "/v1/ask", 60)
    assert error.headers["Retry-After"] == "60"  # §1.7: retry_after equals the header


def test_render_writes_each_member_in_its_wire_form() -> None:
    """A ``datetime`` handed in as ``quota_reset`` leaves as §1.5.2's RFC 3339 UTC ``Z`` to the second."""
    reset = datetime(2026, 12, 4, 0, 0, 0, 123_456, tzinfo=UTC)
    error = ProblemError("quota-exceeded", "x", retry_after=60, extensions={"quota": "ask_daily", "quota_reset": reset})
    body = render_problem(error, instance="/v1/ask", request_id="a" * 32, api_version="2026-12-03")
    assert body["quota_reset"] == "2026-12-04T00:00:00Z"
    assert "supported_versions" not in body  # an absent member stays absent


def test_a_slug_carries_only_its_own_extensions_and_status() -> None:
    with pytest.raises(ValueError, match="unknown problem slug"):
        ProblemError("teapot", "x")
    with pytest.raises(ValueError, match="carries no member"):
        ProblemError("not-found", "x", extensions={"quota": "read_daily"})
    with pytest.raises(ValueError, match="is not answered with"):
        ProblemError("not-found", "x", status=403)
    with pytest.raises(ValueError, match=r"requires \['retry_after'\]"):
        ProblemError("service-unavailable", "x")
    with pytest.raises(ValueError, match="requires"):
        ProblemError("invalid-request", "x")  # invalid_params is always present, perhaps empty: use invalid_request()
    assert ProblemError("rate-limited", "x", retry_after=1).extensions == {"retry_after": 1}  # quota is optional
    # S-116: invalid-request is also a 403 (plain HTTP, a disallowed MCP Origin); no other slug moves.
    assert invalid_request("plain HTTP", status=403).status == 403


def test_a_render_that_breaks_the_schema_fails() -> None:
    with pytest.raises(ValueError, match="request_id"):
        render_problem(ProblemError("internal", "x"), instance="/v1/x", request_id="NOT-HEX", api_version="2026-12-03")
