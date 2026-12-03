"""The policy seed (spec Part 03 §3.2.4): after `migrate`, `window_days` is seeded with `changed_by = 'seed'`,
`search_window()` returns it, and seeding again never overwrites a changed value.
"""

from __future__ import annotations

from datetime import timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from es.config.policy import PolicyDefaultsError, load_policy_defaults, seed_policy

type Conn = psycopg.Connection[tuple[object, ...]]


def window_row(conn: Conn) -> tuple[object, ...] | None:
    return conn.execute("SELECT value, changed_by, version FROM policy_config WHERE key = 'window_days'").fetchone()


def test_migrate_seeds_window_days_and_search_window_returns_it(conn: Conn) -> None:
    days = load_policy_defaults()["window_days"]
    assert window_row(conn) == (days, "seed", 1)
    assert conn.execute("SELECT search_window()").fetchone() == (timedelta(days=days),)


def test_seeding_again_never_overwrites_an_operators_value(conn: Conn) -> None:
    conn.execute(
        "UPDATE policy_config SET value = '60', changed_by = 'operator', version = version + 1 "
        "WHERE key = 'window_days'"
    )
    assert seed_policy(conn, load_policy_defaults()) == []
    assert window_row(conn) == (60, "operator", 2)
    assert conn.execute("SELECT search_window()").fetchone() == (timedelta(days=60),)


def test_a_missing_key_is_seeded_again(conn: Conn) -> None:
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
    assert conn.execute("SELECT search_window()").fetchone() == (None,)  # NULL when the key is missing (§3.2.1)
    assert seed_policy(conn, load_policy_defaults()) == ["window_days"]
    assert window_row(conn) == (load_policy_defaults()["window_days"], "seed", 1)


def test_the_seed_writes_json_values_and_is_all_or_nothing(conn: Conn) -> None:
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
    with pytest.raises(psycopg.errors.CheckViolation):  # 0001's permitted range for window_days is 30 to 90
        seed_policy(conn, {"a_new_key": ["x", 1], "window_days": 7})
    assert conn.execute("SELECT count(*) FROM policy_config WHERE key = 'a_new_key'").fetchone() == (0,)
    assert seed_policy(conn, {"a_new_key": ["x", 1]}) == ["a_new_key"]
    row = conn.execute("SELECT value = %s FROM policy_config WHERE key = 'a_new_key'", [Jsonb(["x", 1])]).fetchone()
    assert row == (True,)


def test_the_seed_refuses_the_opt_out_key(conn: Conn) -> None:
    with pytest.raises(PolicyDefaultsError, match="never seeded"):
        seed_policy(conn, {"voyage_training_opt_out_at": "2026-12-01T00:00:00Z"})
    assert conn.execute("SELECT count(*) FROM policy_config WHERE key = 'voyage_training_opt_out_at'").fetchone() == (
        0,
    )
