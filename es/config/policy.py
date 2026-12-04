"""The policy seed (spec Part 03 §3.2.4): ``config/policy_defaults.toml`` into ``policy_config``; and the register of
recorded operator rulings, ``config/policy_rulings.toml``, that a ruled key's change cites (Part 02 §2.3; ADR-015).

Seeding runs after the migrations, and after any user-state restore (§3.11, M4c.5b), as ``INSERT … ON CONFLICT (key) DO
NOTHING`` with ``changed_by = 'seed'``, so an operator's value is never overwritten. It is the only write to
``policy_config`` outside the audited operator command (Part 02 §2.3, Part 08 §8.12; ``es.ops.policy``). The display
reads its two keys in ``es.api.projection``; SQL reads ``window_days`` through ``search_window()``.

A ruling in the register names the decision (its Appendix B id), the one key it rules on and the values it allows. A
change of ``display_publisher_description`` or ``verbatim_guard_k`` must cite a ruling that allows the new value, so
switching the blurb on needs a new ruling committed here first, through review.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

__all__ = [
    "NEVER_SEEDED",
    "POLICY_DEFAULTS",
    "POLICY_RULINGS",
    "PolicyDefaultsError",
    "Ruling",
    "load_policy_defaults",
    "load_policy_rulings",
    "seed_policy",
]

POLICY_DEFAULTS = Path(__file__).resolve().parents[2] / "config" / "policy_defaults.toml"
POLICY_RULINGS = Path(__file__).resolve().parents[2] / "config" / "policy_rulings.toml"
_RULING_ID = re.compile(r"^[A-Z][A-Z0-9]*-[0-9]+$")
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


@dataclass(frozen=True)
class Ruling:
    """A recorded operator ruling: its decision id, the key it rules on and the values it allows."""

    ruling_id: str
    key: str
    values: tuple[Any, ...]
    summary: str


def load_policy_rulings(path: Path = POLICY_RULINGS) -> dict[str, Ruling]:
    """The register by ruling id. Refuses a malformed id, a repeated id, a malformed key and a ruling without values."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    found: dict[str, Ruling] = {}
    for item in data.get("ruling", []):
        ruling_id, key, values = item.get("id", ""), item.get("key", ""), item.get("values")
        if not _RULING_ID.match(ruling_id) or ruling_id in found:
            raise PolicyDefaultsError(f"{path.name}: ruling id {ruling_id!r} is malformed or repeated")
        if not _KEY.match(key) or not isinstance(values, list) or not values:
            raise PolicyDefaultsError(f"{path.name}: ruling {ruling_id} needs a policy key and its allowed values")
        found[ruling_id] = Ruling(ruling_id, key, tuple(values), str(item.get("summary", "")))
    return found
