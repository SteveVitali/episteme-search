"""The audited policy write path (spec Part 02 §2.3, Part 08 §8.12, Part 03 §3.2.4, §3.11.1; REQ-E1-17; I-15; ADR-015).

``set_policy`` is the only writer of ``policy_config`` after the seed (the ``policy-writer`` lint, ``tests/lint``): the
operator's ``es-admin policy set``, the window command (``set_window``, ``es-admin window set``; M1.7a) and, from
M4c.5b, the restore gate (``restore=True``: no ruling check) all call it. It validates the key, its type and its range,
then, in one transaction, updates the value, ``version + 1``, ``changed_by`` and ``changed_at`` (or inserts an unset
key at version 1) and inserts the ``audit_log`` row with the old and new values and the reason; a change of
``verbatim_guard_k`` also registers its ``guard`` version (§2.2 "Versioning"), and a change of ``window_days`` refreshes
``outlet_window_stats`` concurrently (Part 03 §3.5.3). Any failure rolls the whole change back, so no value commits
without its audit row.

``POLICY_KEYS`` is the key registry of §2.3's table. ``display_publisher_description`` and ``verbatim_guard_k`` change
only after a recorded operator ruling: ``ruling`` names an entry of ``config/policy_rulings.toml``
(``es.config.policy``) that rules on the key and allows the new value. ``voyage_training_opt_out_at`` has no seed: it
is absent until the operator records the time Voyage's training opt-out took effect (§2.10, Q-41), in UTC, never
later than now.

A change of ``verbatim_guard_k`` also writes the ``guard`` version of the new k, which ends every cached summary (§2.2,
``es.llm.summary_cache``). A restricting change (``restricts``: the blurb switch-off, a lower ``blurb_cap_chars`` or
``verbatim_guard_k``; Q-90) saves its ``restrict_policy`` safety record (the key, its old and new values) in the
transaction; a failed upload rolls it back unless ``mirror_later`` (``policy set --mirror-later``; M4c.5a). Any other
change, a lower ``window_days`` included, and the restore gate's write save none (Part 03 §3.11.1).

``console_banner`` (``null`` or ``{"message": string}``) and the three version members (§8.8's object, validated by
``es.shell.terms.valid_versions``) are M4b.3's: ``es-admin banner set|clear`` and ``es-admin terms publish`` write them
through ``set_policy``; ``policy set`` refuses them.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from es.clock import SYSTEM_CLOCK, Clock
from es.config.policy import Ruling, load_policy_rulings
from es.db.audit import write_audit
from es.db.versions import ensure_version
from es.guard.verbatim import GUARD_COMPONENT, guard_version_string
from es.shell.safety import JOURNAL, SafetyRecords, Upload, save_record

__all__ = [
    "BANNER_MAX",
    "GUARD_COMPONENT",
    "POLICY_KEYS",
    "WINDOW_KEY",
    "KeyKind",
    "PolicyChange",
    "PolicyError",
    "PolicyKey",
    "banner_text_ok",
    "parse_value",
    "restricts",
    "set_policy",
    "set_window",
    "show_policy",
    "validate_value",
]

WINDOW_KEY = "window_days"  # §3.5.3: read only through search_window(); written only through set_window
_REFRESH_WINDOW_STATS = "REFRESH MATERIALIZED VIEW CONCURRENTLY outlet_window_stats"
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")  # §1.5.2's form: UTC, Z, seconds


BANNER_MAX = 280  # the operator's broadcast, in characters (assumed; ADR-069)


def banner_text_ok(text: str) -> bool:
    """One line of 1 to ``BANNER_MAX`` characters with no control or format character, trimmed."""
    return (0 < len(text) <= BANNER_MAX and text == text.strip()
            and not any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in text))  # fmt: skip


class PolicyError(ValueError):
    """A policy change refused: nothing was written."""


class KeyKind(StrEnum):
    BOOLEAN = "boolean"
    INTEGER = "integer"
    TIMESTAMP = "timestamp"
    BANNER = "banner"  # null or {"message": string} (Part 08's opening table)
    TERMS = "terms"  # §8.8's {"current", "required", "next", "next_effective_at"}


@dataclass(frozen=True)
class PolicyKey:
    """One key of §2.3's table: its type, its inclusive range, whether a change cites a ruling, and the command that
    sets it."""

    name: str
    kind: KeyKind
    minimum: int | None = None
    maximum: int | None = None
    ruled: bool = False
    command: str = "policy set"


# §2.3's table. `verbatim_guard_k`'s range is ours (ADR-015): at least 1 word (the set form needs a window), at most 50.
# `window_days` is §3.5's (0001's CHECK); the window command (`set_window`, M1.7a) writes it through `set_policy`, which
# refreshes `outlet_window_stats` in the same transaction.
POLICY_KEYS: Mapping[str, PolicyKey] = {
    key.name: key
    for key in (
        PolicyKey("display_publisher_description", KeyKind.BOOLEAN, ruled=True),
        PolicyKey("blurb_cap_chars", KeyKind.INTEGER, 0, 300),
        PolicyKey("verbatim_guard_k", KeyKind.INTEGER, 1, 50, ruled=True),
        PolicyKey("voyage_training_opt_out_at", KeyKind.TIMESTAMP),
        PolicyKey("window_days", KeyKind.INTEGER, 30, 90, command="window"),
        # Part 08's opening table (M4b.1): sign-up's gate 1, changed by `es-admin signup pause|resume` (M4b.4), and
        # gate 4's age, an integer of at least 0 (Q-48: 30).
        PolicyKey("signup_open", KeyKind.BOOLEAN, command="signup"),
        PolicyKey("signup_min_github_age_days", KeyKind.INTEGER, 0, None),
        # M4b.3: the operator's broadcast and the three version members (§8.8), each with its own command.
        PolicyKey("console_banner", KeyKind.BANNER, command="banner"),
        PolicyKey("terms_version", KeyKind.TERMS, command="terms publish"),
        PolicyKey("aup_version", KeyKind.TERMS, command="terms publish"),
        PolicyKey("privacy_version", KeyKind.TERMS, command="terms publish"),
        # M4b.4: the secret-scanning endpoint's switch (§8.4), off until GitHub enrols the key format (H17).
        PolicyKey("secret_scanning_enabled", KeyKind.BOOLEAN),
    )
}


@dataclass(frozen=True)
class PolicyChange:
    key: str
    old: Any  # None when the key was unset
    new: Any
    version: int


def _key(name: str) -> PolicyKey:
    key = POLICY_KEYS.get(name)
    if key is None:
        raise PolicyError(f"unknown policy key {name!r}; known: {', '.join(sorted(POLICY_KEYS))}")
    return key


def parse_value(name: str, text: str) -> Any:
    """The command line's text as the key's JSON value: ``true``/``false``, a decimal integer, or a UTC timestamp."""
    key = _key(name)
    if key.kind is KeyKind.BOOLEAN:
        if text not in ("true", "false"):
            raise PolicyError(f"{name} is a boolean: true or false")
        return text == "true"
    if key.kind is KeyKind.INTEGER:
        if not re.fullmatch(r"-?[0-9]+", text):
            raise PolicyError(f"{name} is an integer")
        return int(text)
    if key.kind is not KeyKind.TIMESTAMP:
        raise PolicyError(f"{name} is set by the `{key.command}` command")
    return text


def validate_value(name: str, value: Any, *, now: datetime) -> None:
    """The key's type and range (§2.3). A timestamp is RFC 3339 in UTC with ``Z`` and seconds, and not later than
    ``now``."""
    key = _key(name)
    if key.kind is KeyKind.BOOLEAN:
        if not isinstance(value, bool):
            raise PolicyError(f"{name} is a boolean")
        return
    if key.kind is KeyKind.INTEGER:
        if not isinstance(value, int) or isinstance(value, bool):
            raise PolicyError(f"{name} is an integer")
        if (key.minimum is not None and value < key.minimum) or (key.maximum is not None and value > key.maximum):
            if key.maximum is None:
                raise PolicyError(f"{name} must be at least {key.minimum}, not {value}")
            raise PolicyError(f"{name} must lie in {key.minimum} to {key.maximum}, not {value}")
        return
    if key.kind in (KeyKind.BANNER, KeyKind.TERMS):
        _validate_object(key, value)
        return
    if not isinstance(value, str) or not _TIMESTAMP.match(value):
        raise PolicyError(f"{name} is a UTC timestamp, YYYY-MM-DDTHH:MM:SSZ")
    try:
        at = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise PolicyError(f"{name}: {value} is not a valid time") from None
    if at > now:
        raise PolicyError(f"{name}: {value} is later than now; record the time the opt-out took effect")


def _validate_object(key: PolicyKey, value: Any) -> None:
    """Part 08's two object keys: ``console_banner`` and the version members (§8.8)."""
    if key.kind is KeyKind.BANNER:
        if value is not None and not (
            isinstance(value, dict)
            and set(value) == {"message"}
            and isinstance(value["message"], str)
            and banner_text_ok(value["message"])
        ):
            raise PolicyError(f'{key.name} is null or {{"message": text}}: one line of 1 to {BANNER_MAX} characters')
        return
    from es.shell.terms import valid_versions  # noqa: PLC0415 -- es.shell.terms writes through this module

    if not valid_versions(value):
        raise PolicyError(f"{key.name} is §8.8's object: current, required, next and next_effective_at")


def restricts(name: str, old: Any, new: Any) -> bool:
    """§3.11.1's restricting ``policy_config`` changes: ``display_publisher_description`` switched off, a lower
    ``blurb_cap_chars`` or ``verbatim_guard_k`` (an unset old value counts as looser)."""
    if name == "display_publisher_description":
        return new is False and old is not False
    if name in ("blurb_cap_chars", "verbatim_guard_k"):
        return old is None or new < old
    return False


def _check_ruling(key: PolicyKey, value: Any, ruling: str | None, rulings: Mapping[str, Ruling]) -> None:
    if ruling is None:
        raise PolicyError(f"{key.name} changes only after a recorded operator ruling: pass --ruling <id>")
    found = rulings.get(ruling)
    if found is None:
        raise PolicyError(f"ruling {ruling} is not in the recorded rulings register")
    if found.key != key.name or not any(type(v) is type(value) and v == value for v in found.values):
        raise PolicyError(f"ruling {ruling} does not allow {key.name} = {json.dumps(value)}")


async def set_policy(
    conn: psycopg.AsyncConnection[Any],
    name: str,
    value: Any,
    *,
    actor: str,
    reason: str,
    ruling: str | None = None,
    restore: bool = False,
    rulings: Mapping[str, Ruling] | None = None,
    clock: Clock = SYSTEM_CLOCK,
    mirror_later: bool = False,
    safety: SafetyRecords = JOURNAL,
) -> PolicyChange:
    """The audited change of one key, in one transaction (the caller's connection must be idle: this opens it).
    ``restore`` is the restore gate's call (§3.11.1): no ruling check and no safety record."""
    key = _key(name)
    validate_value(name, value, now=clock.now())
    if not reason or not reason.strip():
        raise PolicyError("a policy change needs --reason")
    if key.ruled and not restore:
        _check_ruling(key, value, ruling, load_policy_rulings() if rulings is None else rulings)
    async with conn.transaction():
        row = await (
            await conn.execute("SELECT value, version FROM policy_config WHERE key = %s FOR UPDATE", [name])
        ).fetchone()
        if row is not None and type(row[0]) is type(value) and row[0] == value:
            raise PolicyError(f"{name} is already {json.dumps(value)}")
        if row is None:
            written = await (
                await conn.execute(
                    "INSERT INTO policy_config (key, value, version, changed_by) VALUES (%s, %s, 1, %s) "
                    "RETURNING version",
                    [name, Jsonb(value), actor],
                )
            ).fetchone()
        else:
            written = await (
                await conn.execute(
                    "UPDATE policy_config SET value = %s, version = version + 1, changed_by = %s, changed_at = now() "
                    "WHERE key = %s RETURNING version",
                    [Jsonb(value), actor, name],
                )
            ).fetchone()
        if written is None:  # pragma: no cover - the row was read under FOR UPDATE, or inserted
            raise RuntimeError(f"policy_config {name} was not written")
        old = None if row is None else {"value": row[0], "version": row[1]}
        new = {"value": value, "version": written[0], "reason": reason.strip(), "ruling": ruling, "restore": restore}
        if mirror_later:
            new["mirror_later"] = True
        await write_audit(
            conn, actor=actor, action="policy.set", object_kind="policy_config", object_id=name, old=old, new=new
        )
        previous = None if row is None else row[0]
        if not restore and restricts(name, previous, value):
            await save_record(safety, conn, op="restrict_policy", table_name="policy_config", pk=name,
                              image={"key": name, "old": previous, "new": value},
                              upload=Upload.LATER if mirror_later else Upload.NOW)  # fmt: skip
        if name == "verbatim_guard_k":
            await ensure_version(conn, GUARD_COMPONENT, guard_version_string(value))
        if name == WINDOW_KEY:  # §3.5.3: the one stored count follows the window in the same transaction
            await conn.execute(_REFRESH_WINDOW_STATS)
    return PolicyChange(name, None if row is None else row[0], value, int(written[0]))


async def set_window(
    conn: psycopg.AsyncConnection[Any], days: int, *, actor: str, reason: str, clock: Clock = SYSTEM_CLOCK
) -> PolicyChange:
    """The window command (§3.5.3; REQ-F2-16): ``window_days`` through ``set_policy``, so the value, its version, its
    ``audit_log`` row and the concurrent refresh of ``outlet_window_stats`` commit together or not at all. The CHECK and
    the registry hold it to 30 to 90. A shorter window hides the documents past it on every read path in the next
    transaction, with no row rewritten, and ``retention`` deletes them within a day: that deletion cannot be undone."""
    return await set_policy(conn, WINDOW_KEY, days, actor=actor, reason=reason, clock=clock)


async def show_policy(conn: psycopg.AsyncConnection[Any]) -> list[str]:
    """One line per key of the registry and per other stored key: value, version, who changed it and when; an unset
    key reads ``unset``."""
    rows = await (
        await conn.execute("SELECT key, value, version, changed_by, changed_at FROM policy_config ORDER BY key")
    ).fetchall()
    stored = {r[0]: r for r in rows}
    lines = []
    for name in sorted(set(POLICY_KEYS) | set(stored)):
        if name not in stored:
            lines.append(f"{name} = unset")
            continue
        _, value, version, changed_by, changed_at = stored[name]
        at = changed_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines.append(f"{name} = {json.dumps(value)} (version {version}, {changed_by}, {at})")
    return lines
