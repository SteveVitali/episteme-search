"""Terms changes (spec Part 08 §8.8 "Terms changes"; REQ-C6-29; M4b.3): the four members, acceptance, the offer and
the publish rules. Versions and dates are synthetic."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from es.ops.policy import PolicyError, validate_value
from es.shell.terms import NOTICE_DAYS, Offer, Versions, accepted, offer, plan_publish, valid_versions

NOW = datetime(2027, 3, 1, 12, tzinfo=UTC)
TODAY = NOW.date()
IN_FORCE = Versions("2027-01-10", "2027-01-10", None, None)


def _pending(effective: date = date(2027, 4, 1)) -> Versions:
    return Versions("2027-01-10", "2027-01-10", "2027-02-20", datetime(effective.year, effective.month, effective.day,
                                                                       tzinfo=UTC))  # fmt: skip


def test_a_material_version_29_days_away_is_refused_and_30_days_is_published() -> None:
    with pytest.raises(PolicyError, match="30 days' notice"):
        plan_publish(IN_FORCE, "2027-02-20", TODAY + timedelta(days=29), editorial=False, now=NOW)
    published = plan_publish(IN_FORCE, "2027-02-20", TODAY + timedelta(days=NOTICE_DAYS), editorial=False, now=NOW)
    assert published == Versions(
        "2027-01-10", "2027-01-10", "2027-02-20", datetime(2027, 3, 31, tzinfo=UTC), (("2027-02-20", "2027-03-31"),)
    )  # Q-112: the publish records its effective date


def test_editorial_changes_current_only_at_once() -> None:
    assert plan_publish(IN_FORCE, "2027-02-01", TODAY, editorial=True, now=NOW) == Versions(
        "2027-02-01", "2027-01-10", None, None, (("2027-02-01", "2027-03-01"),)
    )  # Q-112: an editorial publish records its effective date too
    with pytest.raises(PolicyError, match="at once"):
        plan_publish(IN_FORCE, "2027-02-01", TODAY + timedelta(days=1), editorial=True, now=NOW)
    with pytest.raises(PolicyError, match="pending"):
        plan_publish(_pending(), "2027-02-25", TODAY, editorial=True, now=NOW)
    with pytest.raises(PolicyError, match="first version"):
        plan_publish(None, "2027-02-01", TODAY, editorial=True, now=NOW)


def test_the_first_version_has_no_notice_to_give() -> None:
    assert plan_publish(None, "2027-02-01", TODAY, editorial=False, now=NOW) == Versions(
        "2027-02-01", "2027-02-01", None, None, (("2027-02-01", "2027-03-01"),)
    )  # Q-112: the effective date is recorded
    later = plan_publish(None, "2027-02-01", TODAY + timedelta(days=3), editorial=False, now=NOW)
    assert later == Versions(
        None, None, "2027-02-01", datetime(2027, 3, 4, tzinfo=UTC), (("2027-02-01", "2027-03-04"),)
    )


def test_a_new_version_is_later_than_every_published_one_and_replaces_a_pending_one() -> None:
    with pytest.raises(PolicyError, match="later than 2027-02-20"):
        plan_publish(_pending(), "2027-02-20", TODAY + timedelta(days=40), editorial=False, now=NOW)
    replaced = plan_publish(_pending(), "2027-02-28", TODAY + timedelta(days=40), editorial=False, now=NOW)
    assert replaced.next == "2027-02-28" and replaced.current == "2027-01-10"
    with pytest.raises(PolicyError, match="not a version"):
        plan_publish(IN_FORCE, "2027-02-30", TODAY + timedelta(days=40), editorial=False, now=NOW)


def test_a_material_acceptable_use_change_ships_with_a_terms_version_of_the_same_date() -> None:
    effective = TODAY + timedelta(days=31)
    with pytest.raises(PolicyError, match="ships with a new Terms version"):
        plan_publish(IN_FORCE, "2027-02-20", effective, editorial=False, now=NOW, terms=IN_FORCE, doc="acceptable-use")
    with pytest.raises(PolicyError, match="ships with a new Terms version"):
        plan_publish(
            IN_FORCE,
            "2027-02-20",
            effective,
            editorial=False,
            now=NOW,
            terms=_pending(date(2027, 5, 1)),
            doc="acceptable-use",
        )
    terms = _pending(effective)
    aup = plan_publish(IN_FORCE, "2027-02-20", effective, editorial=False, now=NOW, terms=terms, doc="acceptable-use")
    assert aup.next == "2027-02-20"
    privacy = plan_publish(IN_FORCE, "2027-02-20", effective, editorial=False, now=NOW, doc="privacy")
    assert privacy.next == "2027-02-20"  # privacy: the same notice, and no acceptance


def test_readers_treat_next_as_current_and_required_from_its_effective_time() -> None:
    pending = _pending()
    at = pending.next_effective_at
    assert at is not None
    assert pending.at(at - timedelta(seconds=1)) == pending
    assert pending.at(at) == Versions("2027-02-20", "2027-02-20", None, None)


def test_acceptance_is_a_date_on_or_after_required_and_pre_launch_never_is() -> None:
    assert accepted("2027-01-10", IN_FORCE, NOW) and accepted("2027-02-01", IN_FORCE, NOW)
    assert not accepted("2027-01-09", IN_FORCE, NOW)
    assert not accepted("pre-launch", IN_FORCE, NOW)
    assert accepted("pre-launch", None, NOW)  # no Terms published: nothing to accept
    after = (_pending().next_effective_at or NOW) + timedelta(days=1)
    assert not accepted("2027-01-10", _pending(), after)  # next is required from its date on


def test_the_offer_is_deferrable_only_during_a_notice_to_an_account_that_accepted_the_version_in_force() -> None:
    assert offer("2027-01-10", IN_FORCE, NOW) is None
    assert offer("pre-launch", IN_FORCE, NOW) == Offer("2027-01-10", None, deferrable=False)
    pending = _pending()
    assert offer("2027-01-10", pending, NOW) == Offer("2027-02-20", pending.next_effective_at, deferrable=True)
    assert offer("2027-02-20", pending, NOW) is None
    assert offer("2026-12-01", pending, NOW) == Offer("2027-02-20", pending.next_effective_at, deferrable=False)
    after = (pending.next_effective_at or NOW) + timedelta(days=1)
    assert offer("2027-01-10", pending, after) == Offer("2027-02-20", None, deferrable=False)


@pytest.mark.parametrize(
    "value",
    [
        None, "2027-01-10", {"current": "2027-01-10"},
        {"current": "2027-01-10", "required": "2027-01-10", "next": "2027-02-20", "next_effective_at": None},
        {"current": "2027-01-10", "required": "2027-02-10", "next": None, "next_effective_at": None},
        {"current": "2027-13-10", "required": None, "next": None, "next_effective_at": None},
        {"current": "2027-01-10", "required": None, "next": "2027-02-20", "next_effective_at": "2027-04-01T05:00:00Z"},
    ],
)  # fmt: skip
def test_a_malformed_version_object_is_refused_by_the_policy_writer(value: object) -> None:
    assert not valid_versions(value)
    with pytest.raises(PolicyError, match=r"§8\.8's object"):
        validate_value("terms_version", value, now=NOW)


def test_the_banner_is_null_or_one_short_line() -> None:
    validate_value("console_banner", None, now=NOW)
    validate_value("console_banner", {"message": "Maintenance tonight at 22:00 UTC."}, now=NOW)
    for bad in ({"message": ""}, {"message": "two\nlines"}, {"message": "x" * 281}, {"text": "x"}, "x",
                {"message": " padded"}, {"message": "zero\u200bwidth"}):  # fmt: skip
        with pytest.raises(PolicyError, match="one line"):
            validate_value("console_banner", bad, now=NOW)


# ---- Q-112 (M4c.10d): each version's effective date --------------------------------------------------------------


def test_a_value_with_or_without_effective_parses_and_a_malformed_map_is_refused() -> None:
    base = {"current": "2027-01-10", "required": "2027-01-10", "next": None, "next_effective_at": None}
    assert Versions.parse(base) == IN_FORCE  # stored before Q-112: still valid, `effective` empty
    dated = Versions.parse(base | {"effective": {"2027-01-10": "2027-01-15"}})
    assert dated is not None and dated.effective_on("2027-01-10") == "2027-01-15"
    assert dated.as_json()["effective"] == {"2027-01-10": "2027-01-15"}
    assert Versions.parse(dated.as_json()) == dated  # round trip
    for bad in ({"2027-01-10": "soon"}, {"v1": "2027-01-15"}, {"2027-02-30": "2027-03-01"}, ["2027-01-10"],
                {"2027-01-10": None}):  # fmt: skip
        assert not valid_versions(base | {"effective": bad}), bad
        with pytest.raises(PolicyError, match=r"§8\.8's object"):
            validate_value("terms_version", base | {"effective": bad}, now=NOW)
    assert not valid_versions(base | {"effective": {}, "other": 1})


def test_published_is_in_effective_or_named_by_a_member() -> None:
    stored_before = _pending()  # no `effective`: its own versions are still published
    assert all(stored_before.published(v) for v in ("2027-01-10", "2027-02-20"))
    assert not stored_before.published("2026-12-22")
    dated = Versions(
        "2027-02-01", "2027-02-01", None, None, (("2027-01-10", "2027-01-12"), ("2027-02-01", "2027-02-03"))
    )
    assert dated.published("2027-01-10") and not dated.published("2027-01-20")


def test_the_value_keeps_effective_when_next_takes_effect() -> None:
    planned = plan_publish(IN_FORCE, "2027-02-20", TODAY + timedelta(days=NOTICE_DAYS), editorial=False, now=NOW)
    at = planned.next_effective_at
    assert at is not None
    seen = planned.at(at)
    assert (seen.current, seen.required, seen.next) == ("2027-02-20", "2027-02-20", None)
    assert seen.effective_on("2027-02-20") == "2027-03-31"


def test_a_replaced_next_leaves_effective_it_never_took_effect() -> None:
    first = plan_publish(IN_FORCE, "2027-02-20", TODAY + timedelta(days=40), editorial=False, now=NOW)
    assert first.effective_on("2027-02-20") == "2027-04-10"
    replaced = plan_publish(first, "2027-02-28", TODAY + timedelta(days=45), editorial=False, now=NOW)
    assert replaced.next == "2027-02-28" and replaced.effective_on("2027-02-28") == "2027-04-15"
    assert replaced.effective_on("2027-02-20") is None and not replaced.published("2027-02-20")


def test_the_launch_day_needs_only_the_three_publish_commands() -> None:
    """§8.8 and §8.10 as amended: a version named by its writing date takes the launch day at publish, today or later,
    with no rename; the Acceptable Use first version needs no Terms version beside it."""
    for launch in (TODAY, TODAY + timedelta(days=9)):
        terms = plan_publish(None, "2026-12-30", launch, editorial=False, now=NOW)
        aup = plan_publish(None, "2026-12-30", launch, editorial=False, now=NOW, terms=terms, doc="acceptable-use")
        privacy = plan_publish(None, "2026-12-30", launch, editorial=False, now=NOW, doc="privacy")
        for value in (terms, aup, privacy):
            seen = value.at(datetime(launch.year, launch.month, launch.day, tzinfo=UTC))
            assert seen.current == "2026-12-30" and seen.effective_on("2026-12-30") == launch.isoformat()
