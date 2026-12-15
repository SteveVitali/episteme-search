"""M3.1's pure rules (spec Part 08 §8.6; Part 03 §3.9.1; Part 01 §1.7): the outcome table, the refusal's reset and
retry, the variant step 11 charges, the request id as the ledger's dedup id, and ``config/metering.toml``'s loader.
The database legs are ``tests/db/test_metering.py``."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from es.api.registry import REGISTRY
from es.api.routes.search import ENTRY as EP_01
from es.api.routes.search import FIRST_PAGE, LATER_PAGE
from es.api.routes.similar import ENTRY as EP_04
from es.config.metering import METERING_FILE, MeteringConfigError, load_metering
from es.config.quotas import load_quotas
from es.shell.metering import (
    Charge,
    Drift,
    DriftReport,
    MeterState,
    Outcome,
    _call_id,
    _keeps,
    _outcome,
    _refused,
    variant_for,
)
from tests.lint.harness import check_config_readers
from tests.support.pins import REPO_ROOT

DAY = datetime(2026, 12, 1, tzinfo=UTC)  # synthetic


class _Parsed:
    def __init__(self, after: str | None) -> None:
        self.query = type("Q", (), {"after": after})()


def test_a_2xx_keeps_and_any_other_status_refunds() -> None:
    """§8.6: a non-2xx refunds every daily unit and writes no event; a 2xx keeps unless a later ticket selected."""
    for status in (200, 201, 204):
        assert _outcome(None, status) is Outcome.KEEP
        assert _outcome(Outcome.REPLAY, status) is Outcome.REPLAY
        assert _outcome(Outcome.UNMETERED, status) is Outcome.UNMETERED
    for status in (400, 401, 404, 409, 429, 500, 503):
        assert _outcome(None, status) is Outcome.REFUND
        assert _outcome(Outcome.KEEP, status) is Outcome.REFUND  # nothing turns a failure into a charge
        assert _outcome(Outcome.REPLAY, status) is Outcome.REFUND


def test_only_a_409_carries_the_paid_conflict() -> None:
    """§8.6's one exception: the 409 after the request's own paid summary call keeps ``summary_daily`` alone."""
    assert _outcome(Outcome.PAID_CONFLICT, 409) is Outcome.PAID_CONFLICT
    assert _outcome(Outcome.PAID_CONFLICT, 500) is Outcome.REFUND
    assert _outcome(Outcome.PAID_CONFLICT, 200) is Outcome.KEEP
    summary, read = Charge("summary_daily", DAY), Charge("read_daily", DAY)
    assert _keeps(Outcome.PAID_CONFLICT, summary) and not _keeps(Outcome.PAID_CONFLICT, read)
    assert _keeps(Outcome.KEEP, read) and not _keeps(Outcome.REFUND, read) and not _keeps(Outcome.REPLAY, read)


def test_a_refusal_names_the_next_utc_midnight_and_the_seconds_to_it() -> None:
    """§1.7's ``quota-exceeded``: ``quota``, ``quota_reset`` (00:00Z of the next day) and ``retry_after`` (equal to the
    header), all from the request's one database-clock reading."""
    plan = load_quotas().plan()
    state = MeterState(
        UUID(int=1), UUID(int=2), plan, called_at=DAY + timedelta(hours=17, seconds=30), window_start=DAY
    )
    problem = _refused("search_daily", state)
    assert problem.status == 429 and problem.spec.slug == "quota-exceeded"
    assert problem.extensions["quota"] == "search_daily"
    assert problem.extensions["quota_reset"] == DAY + timedelta(days=1)
    assert problem.extensions["retry_after"] == 7 * 3600 - 30 == int(problem.headers["Retry-After"])
    state.called_at = DAY + timedelta(days=1) - timedelta(microseconds=1)
    assert _refused("read_daily", state).extensions["retry_after"] == 1  # never 0
    with pytest.raises(RuntimeError):
        _refused("read_daily", MeterState(UUID(int=1), UUID(int=2), plan))


def test_step_11_charges_the_variant_the_parsed_request_names() -> None:
    """EP-01 and EP-04: a first page charges ``search_daily``, a later page ``read_daily`` (§1.2.1); a one-variant
    entry charges its one; an entry with several variants and no ``variant_of`` leaves the choice to its handler."""
    for entry in (EP_01, EP_04):
        assert variant_for(entry, _Parsed(None)) is FIRST_PAGE
        assert variant_for(entry, _Parsed("cursor")) is LATER_PAGE
    for entry in REGISTRY:
        if len(entry.metering) == 1:
            assert variant_for(entry, None) is entry.metering[0]
        elif entry.ep_id in {"EP-05", "EP-06"}:  # whether the request called Claude is known only when it ends
            assert variant_for(entry, None) is None
        else:
            assert entry.variant_of is not None, entry.ep_id  # every other multi-variant entry names its choice
    assert variant_for(replace(EP_01, variant_of=None), _Parsed(None)) is None
    with pytest.raises(RuntimeError, match="not one of its metering variants"):
        variant_for(replace(EP_01, variant_of=lambda _: "no_such_variant"), _Parsed(None))


def test_the_call_id_is_the_request_id() -> None:
    """§8.6: ``call_id`` equals ``Episteme-Request-Id``, so a second write of one request is refused by the key."""
    assert _call_id("0123456789abcdef0123456789abcdef") == UUID("01234567-89ab-cdef-0123-456789abcdef")


def test_the_drift_report_alerts_on_any_negative_row_or_too_much_positive_drift() -> None:
    """§8.6's alerts: any negative drift, or a day's total positive drift above the bound (20, assumed)."""
    a, b = UUID(int=1), UUID(int=2)
    quiet = DriftReport(DAY, (Drift(a, "search_daily", 12, 2), Drift(b, "read_daily", 13, 3)), 20)
    assert quiet.positive_total == 20 and not quiet.negative and not quiet.alert
    assert DriftReport(DAY, (*quiet.rows, Drift(b, "ask_daily", 1, 0)), 20).alert
    negative = DriftReport(DAY, (Drift(a, "search_daily", 0, 1),), 20)
    assert negative.negative and negative.alert


def test_the_drift_bound_is_read_from_its_file(tmp_path: Path) -> None:
    assert load_metering().positive_drift_alert == 20  # §8.6: "above 20 units (assumed, in configuration)"
    assert METERING_FILE == REPO_ROOT / "config" / "metering.toml"
    for text, message in (
        ("[quota_check]\npositive_drift_alert = -1\n", "non-negative"),
        ("[quota_check]\npositive_drift_alert = 2.5\n", "non-negative"),
        ("[quota_check]\npositive_drift_alert = 20\nnegative = 1\n", "exactly"),
        ("[quota_check]\npositive_drift_alert = 20\n[other]\n", r"exactly \[quota_check\]"),
    ):
        path = tmp_path / "metering.toml"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(MeteringConfigError, match=message):
            load_metering(path)
    assert check_config_readers(REPO_ROOT) == []
