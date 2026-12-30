"""Terms changes without email (spec Part 08 §8.8 "Terms changes"; the opening ``policy_config`` table; REQ-C6-29;
M4b.3, ADR-069).

**The members.** ``terms_version``, ``aup_version`` and ``privacy_version`` each hold
``{"current", "required", "next", "next_effective_at", "effective"}``: ``current`` the text in force, ``required`` the
newest material version in force, ``next`` and ``next_effective_at`` a published material version not yet in force, and
``effective`` each published version's effective date, the one its ``--effective`` gave it (Q-112, M4c.10d): a version
is named by the date its file was written, so the date a page shows comes from here, never from the name. Versions and
``effective``'s dates are ``YYYY-MM-DD``; ``next_effective_at`` is ``YYYY-MM-DDT00:00:00Z``. A value stored before
``effective`` existed has none and still parses (``Versions.effective`` defaults to empty). ``Versions.at`` is how every
reader sees a value: from ``next_effective_at`` on, ``next`` is ``current`` and ``required``, so no job runs at that
moment. **Published** (``Versions.published``) means in ``effective`` or named by ``current``, ``required`` or ``next``.

**Acceptance** (Terms only; ``tos_version`` records the Terms version alone): an account has accepted when its
``tos_version`` is a date on or after ``required``; ``pre-launch`` never is. ``offer`` is what the acceptance page
shows: the newest published version, not deferrable while ``required`` is not accepted, deferrable while it offers a
pending ``next`` during its notice.

**Publishing** (``publish``, ``es-admin terms publish <doc> <version> --effective <date> [--editorial]``):

- a material version needs an effective date at least 30 days away (29 is refused) and becomes ``next``, replacing a
  pending one, which leaves ``effective``: it never took effect;
- ``--editorial`` changes ``current`` only, at once (``--effective`` not later than today), and sends no notice;
- a document's first version has no one to notify: it is ``current`` and ``required`` when its date has come, else
  ``next`` (ADR-069);
- a material Acceptable Use change ships with a new Terms version: it is refused unless a Terms ``next`` with the same
  effective date is published first (§8.8, O1);
- a material privacy change takes the same 30-day notice, with no acceptance record.

Every publish adds its version and ``--effective`` date to ``effective``. Each publish is one ``set_policy`` call (the
audited writer, I-15) inside a transaction that read the value under ``FOR UPDATE``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any, Final

import psycopg

from es.clock import SYSTEM_CLOCK, Clock
from es.ops.policy import PolicyChange, PolicyError, set_policy

__all__ = [
    "DOCS",
    "NOTICE_DAYS",
    "PRE_LAUNCH",
    "TERMS_DOC",
    "Offer",
    "Versions",
    "accepted",
    "offer",
    "plan_publish",
    "publish",
    "read_versions",
    "valid_versions",
]

TERMS_DOC: Final = "terms"
AUP_DOC: Final = "acceptable-use"
PRIVACY_DOC: Final = "privacy"
DOCS: Final = {TERMS_DOC: "terms_version", AUP_DOC: "aup_version", PRIVACY_DOC: "privacy_version"}
NOTICE_DAYS: Final = 30
PRE_LAUNCH: Final = "pre-launch"
_VERSION = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MEMBERS: Final = frozenset({"current", "required", "next", "next_effective_at"})
EFFECTIVE: Final = "effective"  # Q-112: a member added to the stored object; a value without it is still valid


def _is_version(value: object) -> bool:
    if not isinstance(value, str) or not _VERSION.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True, slots=True)
class Versions:
    current: str | None
    required: str | None
    next: str | None
    next_effective_at: datetime | None
    effective: tuple[tuple[str, str], ...] = ()  # (version, its effective date), sorted by version (Q-112)

    @classmethod
    def parse(cls, value: Any) -> Versions | None:
        """The stored object, or ``None`` for an unset or malformed value (no default is guessed)."""
        if not valid_versions(value):
            return None
        at = value["next_effective_at"]
        return cls(value["current"], value["required"], value["next"],
                   None if at is None else datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC),
                   _pairs(value.get(EFFECTIVE) or {}))  # fmt: skip

    def at(self, now: datetime) -> Versions:
        """The value as readers see it at ``now``: a ``next`` whose time has come is ``current`` and ``required``."""
        if self.next is not None and self.next_effective_at is not None and now >= self.next_effective_at:
            return replace(self, current=self.next, required=self.next, next=None, next_effective_at=None)
        return self

    def pending(self, now: datetime) -> bool:
        return self.at(now).next is not None

    def effective_on(self, version: str) -> str | None:
        """The effective date ``terms publish`` gave ``version``, or ``None`` (a value stored before Q-112, or a
        version never published)."""
        return dict(self.effective).get(version)

    def published(self, version: str) -> bool:
        """In ``effective``, or named by ``current``, ``required`` or ``next``: a value stored before ``effective``
        existed never hides its own versions."""
        return version in dict(self.effective) or version in (self.current, self.required, self.next)

    def as_json(self) -> dict[str, Any]:
        at = None if self.next_effective_at is None else _stamp(self.next_effective_at)
        return {"current": self.current, "required": self.required, "next": self.next, "next_effective_at": at,
                EFFECTIVE: dict(self.effective)}  # fmt: skip


def _pairs(effective: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(effective.items()))


def _valid_effective(value: dict[str, Any]) -> bool:
    effective = value.get(EFFECTIVE, {})
    return isinstance(effective, dict) and all(_is_version(k) and _is_version(v) for k, v in effective.items())


def valid_versions(value: Any) -> bool:
    """``value`` is §8.8's object: the four members and, since Q-112, optionally ``effective``; versions ``YYYY-MM-DD``
    or null, ``next`` and its time together, ``required`` never later than ``current``, and ``effective`` a map from
    versions to dates."""
    if not isinstance(value, dict) or set(value) - {EFFECTIVE} != _MEMBERS or not _valid_effective(value):
        return False
    if any(value[m] is not None and not _is_version(value[m]) for m in ("current", "required", "next")):
        return False
    at = value["next_effective_at"]
    if (value["next"] is None) != (at is None):
        return False
    if at is not None:
        if not isinstance(at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T00:00:00Z", at):
            return False
        if not _is_version(at[:10]):
            return False
    current, required = value["current"], value["required"]
    return not (required is not None and (current is None or required > current))


async def read_versions(conn: psycopg.AsyncConnection[Any], doc: str = TERMS_DOC) -> Versions | None:
    row = await (await conn.execute("SELECT value FROM policy_config WHERE key = %s", [DOCS[doc]])).fetchone()
    return None if row is None else Versions.parse(row[0])


def accepted(tos_version: str | None, versions: Versions | None, now: datetime) -> bool:
    """§8.8: ``tos_version`` is a date on or after ``required`` (no required version: nothing to accept)."""
    required = None if versions is None else versions.at(now).required
    if required is None:
        return True
    return _is_version(tos_version) and str(tos_version) >= required


@dataclass(frozen=True, slots=True)
class Offer:
    """What the acceptance page offers: the version, its effective time when it is not yet in force, and whether the
    page may be deferred (only during a notice, for an account that accepted the version in force)."""

    version: str
    effective_at: datetime | None
    deferrable: bool


def offer(tos_version: str | None, versions: Versions | None, now: datetime) -> Offer | None:
    if versions is None:
        return None
    seen = versions.at(now)
    newest = seen.next or seen.current
    if not accepted(tos_version, seen, now) and newest is not None:
        return Offer(newest, seen.next_effective_at, deferrable=False)
    if seen.next is not None and not (_is_version(tos_version) and str(tos_version) >= seen.next):
        return Offer(seen.next, seen.next_effective_at, deferrable=True)
    return None


def plan_publish(
    old: Versions | None, version: str, effective: date, *, editorial: bool, now: datetime,
    terms: Versions | None = None, doc: str = TERMS_DOC,
) -> Versions:  # fmt: skip
    """The value a publish writes, or ``PolicyError``. ``terms`` is the Terms value (for an Acceptable Use publish)."""
    if not _is_version(version):
        raise PolicyError(f"{version!r} is not a version (YYYY-MM-DD)")
    today = now.astimezone(UTC).date()
    seen = (old or Versions(None, None, None, None)).at(now)
    newest = max((v for v in (seen.current, seen.next) if v is not None), default=None)
    if newest is not None and version <= newest:
        raise PolicyError(f"{doc} {version}: a new version must be later than {newest}")
    published = dict(seen.effective) | {version: effective.isoformat()}
    if editorial:
        if seen.current is None:
            raise PolicyError(f"{doc} has no version in force; its first version is not an editorial change")
        if seen.next is not None:
            raise PolicyError(f"{doc} {seen.next} is pending; an editorial change waits until it is in force")
        if effective > today:
            raise PolicyError("an editorial change takes effect at once: --effective is today or earlier")
        return replace(seen, current=version, effective=_pairs(published))
    if seen.current is None and seen.next is None:  # the first version: no account accepted an earlier one
        if effective <= today:
            return Versions(version, version, None, None, _pairs(published))
        return Versions(None, None, version, _midnight(effective), _pairs(published))
    if (effective - today).days < NOTICE_DAYS:
        raise PolicyError(
            f"{doc} {version}: a material change needs {NOTICE_DAYS} days' notice; --effective {effective} is "
            f"{(effective - today).days} days away"
        )
    if doc == AUP_DOC:
        pending = None if terms is None else terms.at(now)
        if pending is None or pending.next is None or pending.next_effective_at != _midnight(effective):
            raise PolicyError("a material Acceptable Use change ships with a new Terms version: publish the Terms "
                              f"version effective {effective} first")  # fmt: skip
    if seen.next is not None:  # replaced before it took effect: it never did (Q-112)
        published.pop(seen.next, None)
    return Versions(seen.current, seen.required, version, _midnight(effective), _pairs(published))


async def publish(
    conn: psycopg.AsyncConnection[Any], doc: str, version: str, effective: date, *, editorial: bool, actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> PolicyChange:  # fmt: skip
    """``es-admin terms publish``: the value read under ``FOR UPDATE``, the plan, then the audited write, in one
    transaction (the caller's connection must be idle)."""
    if doc not in DOCS:
        raise PolicyError(f"unknown document {doc!r}; known: {', '.join(DOCS)}")
    key = DOCS[doc]
    async with conn.transaction():
        row = await (await conn.execute("SELECT value FROM policy_config WHERE key = %s FOR UPDATE", [key])).fetchone()
        if row is not None and Versions.parse(row[0]) is None:
            raise PolicyError(f"{key} holds a value that is not §8.8's object; fix it before publishing")
        old = None if row is None else Versions.parse(row[0])
        terms = await read_versions(conn, TERMS_DOC) if doc == AUP_DOC else None
        now = clock.now()
        new = plan_publish(old, version, effective, editorial=editorial, now=now, terms=terms, doc=doc)
        kind = "editorial" if editorial else "material"
        reason = f"terms publish {doc} {version} --effective {effective.isoformat()} ({kind})"
        return await set_policy(conn, key, new.as_json(), actor=actor, reason=reason, clock=clock)
