"""The policy seed (spec Part 03 §3.2.4): ``config/policy_defaults.toml`` into ``policy_config``.

Seeding runs after the migrations, and after any user-state restore (§3.11, M4c.5b), as ``INSERT … ON CONFLICT (key) DO
NOTHING`` with ``changed_by = 'seed'``, so an operator's value is never overwritten. It is the only write to
``policy_config`` outside the audited operator command (Part 02 §2.3, Part 08 §8.12). The ``policy_config`` reader joins
this module with the first ticket that reads a key in Python; SQL reads ``window_days`` through ``search_window()``.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

__all__ = ["NEVER_SEEDED", "POLICY_DEFAULTS", "PolicyDefaultsError", "load_policy_defaults", "seed_policy"]

POLICY_DEFAULTS = Path(__file__).resolve().parents[2] / "config" / "policy_defaults.toml"
# Keys a seed must never write: their absence is the rule until a human records them (Q-41; invariant I-4).
NEVER_SEEDED = frozenset({"voyage_training_opt_out_at"})
_KEY = re.compile(r"^[a-z][a-z0-9_]*$")


class PolicyDefaultsError(ValueError):
    """The defaults file holds something the seed may not write."""


def load_policy_defaults(path: Path = POLICY_DEFAULTS) -> dict[str, Any]:
    """The seed values by key. Refuses a nested table, a malformed key and a key that is never seeded."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    for key, value in data.items():
        if not _KEY.match(key):
            raise PolicyDefaultsError(f"{path.name}: {key!r} is not a policy key (lower_snake_case)")
        if key in NEVER_SEEDED:
            raise PolicyDefaultsError(f"{path.name}: {key} is never seeded; the operator records it (Q-41)")
        if isinstance(value, dict):
            raise PolicyDefaultsError(f"{path.name}: {key} is a table; a policy value is a scalar or an array")
    return data


def seed_policy(conn: psycopg.Connection[tuple[object, ...]], defaults: Mapping[str, Any]) -> list[str]:
    """Insert every missing key with ``changed_by = 'seed'`` in one transaction; return the keys inserted."""
    inserted: list[str] = []
    with conn.transaction():
        for key, value in sorted(defaults.items()):
            if key in NEVER_SEEDED:
                raise PolicyDefaultsError(f"{key} is never seeded; the operator records it (Q-41)")
            row = conn.execute(
                "INSERT INTO policy_config (key, value, changed_by) VALUES (%s, %s, 'seed') "
                "ON CONFLICT (key) DO NOTHING RETURNING key",
                [key, Jsonb(value)],
            ).fetchone()
            if row is not None:
                inserted.append(key)
    return inserted
