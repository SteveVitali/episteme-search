"""The audited policy write path and ``es-admin policy`` (es.ops.policy; spec Part 02 §2.3, Part 08 §8.12; REQ-E1-17;
M1.3 AC-7, AC-12). The writes run as ``es_api``, the role ``es-admin`` connects as; the checks read as the owner."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from es.config.policy import Ruling, load_policy_defaults, load_policy_rulings, seed_policy
from es.db.migrate import migrate
from es.guard.verbatim import guard_version_string
from es.ops import admin
from es.ops.policy import GUARD_COMPONENT, POLICY_KEYS, PolicyError, set_policy, show_policy
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.pipeline import run

RULINGS = {
    "T-1": Ruling("T-1", "display_publisher_description", (True,), "fixture: the switch on"),
    "T-2": Ruling("T-2", "verbatim_guard_k", (12,), "fixture: k = 12"),
}
OPT_OUT = "voyage_training_opt_out_at"


def _set(db: Database, key: str, value: Any, **kw: Any) -> Any:
    async def body() -> Any:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await set_policy(conn, key, value, actor="test-operator", **({"reason": "fixture"} | kw))

    return run(body())


def _row(conn: psycopg.Connection[Any], key: str) -> tuple[Any, ...] | None:
    return conn.execute(
        "SELECT value, version, changed_by, changed_at FROM policy_config WHERE key = %s", [key]
    ).fetchone()


def _audits(conn: psycopg.Connection[Any]) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT actor, object_id, old_value, new_value FROM audit_log WHERE action = 'policy.set' ORDER BY audit_id"
    ).fetchall()


def test_a_change_commits_value_version_and_its_audit_row_together(db: Database, conn: psycopg.Connection[Any]) -> None:
    seeded = _row(conn, "blurb_cap_chars")
    assert seeded is not None and seeded[:3] == (300, 1, "seed")
    change = _set(db, "blurb_cap_chars", 120, reason="  shorter cards  ")
    assert (change.old, change.new, change.version) == (300, 120, 2)
    row = _row(conn, "blurb_cap_chars")
    assert row is not None and row[:3] == (120, 2, "test-operator") and row[3] > seeded[3]
    assert _audits(conn) == [
        ("test-operator", "blurb_cap_chars", {"value": 300, "version": 1},
         {"value": 120, "version": 2, "reason": "shorter cards", "ruling": None, "restore": False}),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("blurb_cap_chars", 301, "must lie in 0 to 300"),
        ("blurb_cap_chars", -1, "must lie in 0 to 300"),
        ("blurb_cap_chars", "120", "is an integer"),
        ("blurb_cap_chars", True, "is an integer"),
        ("verbatim_guard_k", 0, "must lie in 1 to 50"),
        ("display_publisher_description", 1, "is a boolean"),
        ("window_days", 29, "must lie in 30 to 90"),
        ("no_such_key", 1, "unknown policy key"),
        ("blurb_cap_chars", 300, "is already 300"),
    ],
)
def test_a_wrong_type_a_value_out_of_range_an_unknown_key_or_no_change_is_refused(
    db: Database, conn: psycopg.Connection[Any], key: str, value: Any, message: str
) -> None:
    before = conn.execute("SELECT * FROM policy_config ORDER BY key").fetchall()
    with pytest.raises(PolicyError, match=message):
        _set(db, key, value, rulings=RULINGS, ruling="T-2")
    assert conn.execute("SELECT * FROM policy_config ORDER BY key").fetchall() == before
    assert _audits(conn) == []


def test_a_change_without_a_reason_is_refused(db: Database, conn: psycopg.Connection[Any]) -> None:
    for reason in ("", "   "):
        with pytest.raises(PolicyError, match="needs --reason"):
            _set(db, "blurb_cap_chars", 100, reason=reason)
    assert _audits(conn) == []


@pytest.mark.parametrize(
    ("ruling", "value", "message"),
    [
        (None, True, "only after a recorded operator ruling"),
        ("Q-999", True, "not in the recorded rulings register"),
        ("Q-53", True, "does not allow display_publisher_description = true"),  # a ruling on another key
        ("Q-22", True, "does not allow display_publisher_description = true"),  # the committed ruling: off only
    ],
)
def test_the_blurb_switch_does_not_change_without_a_recorded_ruling_that_allows_the_value(
    db: Database, conn: psycopg.Connection[Any], ruling: str | None, value: bool, message: str
) -> None:
    with pytest.raises(PolicyError, match=message):
        _set(db, "display_publisher_description", value, ruling=ruling)
    assert _row(conn, "display_publisher_description") is not None
    assert _row(conn, "display_publisher_description")[0] is False  # type: ignore[index]
    assert _audits(conn) == []


def test_the_committed_register_holds_q_22_and_q_53_and_a_ruling_that_allows_the_value_admits_it(
    db: Database, conn: psycopg.Connection[Any]
) -> None:
    register = load_policy_rulings()
    assert (register["Q-22"].key, register["Q-22"].values) == ("display_publisher_description", (False,))
    assert (register["Q-53"].key, register["Q-53"].values) == ("verbatim_guard_k", (10,))
    _set(db, "display_publisher_description", True, ruling="T-1", rulings=RULINGS)
    assert _audits(conn)[-1][3]["ruling"] == "T-1"
    _set(db, "display_publisher_description", False, ruling="Q-22")  # back off under the recorded ruling
    row = _row(conn, "display_publisher_description")
    assert row is not None and row[:2] == (False, 3)


def test_a_change_of_k_registers_its_guard_version_in_the_same_transaction(
    db: Database, conn: psycopg.Connection[Any]
) -> None:
    _set(db, "verbatim_guard_k", 12, ruling="T-2", rulings=RULINGS)
    versions = conn.execute("SELECT version FROM pipeline_versions WHERE component = %s", [GUARD_COMPONENT]).fetchall()
    assert (guard_version_string(12),) in versions
    # The same transaction: a refused version row leaves k unchanged.
    conn.execute(
        "CREATE FUNCTION refuse_version() RETURNS trigger LANGUAGE plpgsql AS "
        "$$BEGIN RAISE EXCEPTION 'version refused'; END$$"
    )
    conn.execute(
        "CREATE TRIGGER refuse_version BEFORE INSERT ON pipeline_versions FOR EACH ROW "
        "EXECUTE FUNCTION refuse_version()"
    )
    with pytest.raises(psycopg.errors.RaiseException, match="version refused"):
        _set(db, "verbatim_guard_k", 10, ruling="Q-53")
    assert _row(conn, "verbatim_guard_k")[:2] == (12, 2)  # type: ignore[index]
    assert [a[3]["value"] for a in _audits(conn)] == [12]


def test_a_change_whose_audit_row_fails_does_not_commit(db: Database, conn: psycopg.Connection[Any]) -> None:
    """AC-7: no value commits without its audit row. A trigger refuses the audit insert; the value stays."""
    conn.execute(
        "CREATE FUNCTION refuse_audit() RETURNS trigger LANGUAGE plpgsql AS "
        "$$BEGIN RAISE EXCEPTION 'audit refused'; END$$"
    )
    conn.execute("CREATE TRIGGER refuse_audit BEFORE INSERT ON audit_log FOR EACH ROW EXECUTE FUNCTION refuse_audit()")
    before = _row(conn, "blurb_cap_chars")
    with pytest.raises(psycopg.errors.RaiseException, match="audit refused"):
        _set(db, "blurb_cap_chars", 50)
    assert _row(conn, "blurb_cap_chars") == before
    with pytest.raises(psycopg.errors.RaiseException):
        _set(db, OPT_OUT, "2026-01-01T00:00:00Z")
    assert _row(conn, OPT_OUT) is None


# ---- AC-12: the opt-out key --------------------------------------------------------------------------------------


def _admin(db: Database, monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
    monkeypatch.setattr(admin.log, "handlers", [])  # main installs its handler on this test's standard error
    return admin.main(list(argv))


def test_the_opt_out_key_is_unset_after_the_seed_and_policy_show_says_so(
    db: Database, conn: psycopg.Connection[Any], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    assert _row(conn, OPT_OUT) is None
    assert _admin(db, monkeypatch, "policy", "show") == 0
    out = capfd.readouterr().out.splitlines()
    assert f"{OPT_OUT} = unset" in out
    assert any(line.startswith("display_publisher_description = false (version 1, seed, ") for line in out)
    assert {line.split(" = ")[0] for line in out} >= set(POLICY_KEYS)


def test_policy_set_records_the_opt_out_time_with_its_audit_row_and_a_rerun_seed_leaves_it(
    db: Database, conn: psycopg.Connection[Any], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    at = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert _admin(db, monkeypatch, "policy", "set", OPT_OUT, at, "--reason", "opt-out confirmed") == 0
    assert "policy voyage_training_opt_out_at set (version 1)" in capfd.readouterr().err
    row = _row(conn, OPT_OUT)
    assert row is not None and row[:3] == (at, 1, "es-admin") and row[3] is not None
    assert _audits(conn) == [
        ("es-admin", OPT_OUT, None, {"value": at, "version": 1, "reason": "opt-out confirmed", "ruling": None,
                                     "restore": False}),
    ]  # fmt: skip
    # Re-running migrate and the seed leaves the recorded value (the seed never writes this key).
    with psycopg.connect(db.dsn, autocommit=True) as owner:
        assert migrate(owner).applied == ()
        assert seed_policy(owner, load_policy_defaults()) == []
    assert _row(conn, OPT_OUT) == row


@pytest.mark.parametrize(
    "value",
    [
        "2026-01-01",  # no time
        "2026-01-01T00:00:00+00:00",  # an offset, not Z
        "2026-01-01T00:00:00.5Z",  # fractional seconds
        "2026-01-01 00:00:00Z",
        "2026-02-30T00:00:00Z",  # not a time
        "2026-01-01T05:00:00-05:00",  # not UTC
        "garbage",
    ],
)
def test_a_malformed_or_non_utc_opt_out_time_is_refused(
    db: Database, conn: psycopg.Connection[Any], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str],
    value: str,
) -> None:  # fmt: skip
    assert _admin(db, monkeypatch, "policy", "set", OPT_OUT, value, "--reason", "x") == 1
    assert OPT_OUT in capfd.readouterr().err
    assert _row(conn, OPT_OUT) is None and _audits(conn) == []


def test_a_future_opt_out_time_is_refused(db: Database, conn: psycopg.Connection[Any]) -> None:
    later = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with pytest.raises(PolicyError, match="later than now"):
        _set(db, OPT_OUT, later)
    assert _row(conn, OPT_OUT) is None


def test_the_cli_refuses_window_days_a_ruled_key_without_a_ruling_and_a_missing_reason(
    db: Database, conn: psycopg.Connection[Any], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    assert _admin(db, monkeypatch, "policy", "set", "window_days", "60", "--reason", "x") == 1
    assert "set by the `window` command" in capfd.readouterr().err
    assert _admin(db, monkeypatch, "policy", "set", "display_publisher_description", "true", "--reason", "x") == 1
    assert "recorded operator ruling" in capfd.readouterr().err
    assert _admin(db, monkeypatch, "policy", "set", "blurb_cap_chars", "ten", "--reason", "x") == 1
    assert "is an integer" in capfd.readouterr().err
    with pytest.raises(SystemExit) as exit_info:
        _admin(db, monkeypatch, "policy", "set", "blurb_cap_chars", "10")
    assert exit_info.value.code == 2
    with pytest.raises(SystemExit):
        _admin(db, monkeypatch, "policy", "set", "unknown_key", "10", "--reason", "x")
    assert _audits(conn) == []


def test_show_policy_reports_a_stored_key_outside_the_registry(db: Database) -> None:
    async def body() -> list[str]:
        async with await connect(db.dsn) as conn:
            await conn.execute("INSERT INTO policy_config (key, value, changed_by) VALUES ('a_later_key', '1', 'seed')")
            return await show_policy(conn)

    assert any(line.startswith("a_later_key = 1 (version 1, seed, ") for line in run(body()))
