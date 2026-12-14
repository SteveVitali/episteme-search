#!/usr/bin/env python3
"""`eval-replay`'s Actions cache across UTC months (M1.10b, ADR-042; Part 10 §10.12, §10.6; REQ-D3-02, REQ-E1-05).

The one definition of the month arithmetic, the seed window, the admission horizon and the cache key grammar. Both
`eval/es_eval/replay.py` (the keys, the seed restore and the prune) and this script's deletion job read them here, so
the horizon the prune admits against and the deletion's own timing cannot drift apart.

- A month's key is ``eval-replay-<manifest hash, 16 hex>-<extraction_vid>-<YYYY-MM>``; a partial copy on ``main`` adds
  ``-partial-<run id>-<run attempt>`` (ADR-040).
- **The seed window.** For the first ``SEED_WINDOW`` (7 days) of a UTC month, ``main`` may restore the previous month's
  copy when the month has no entry of its own.
- **The horizon of month M**: the first instant of M+1, plus the seed window, plus ``DELETION_CADENCE`` (1 day: the
  deletion runs on every scheduled run on ``main``) plus ``DELETION_MARGIN`` (2 days: a delayed or dropped scheduled
  run, and a failed deletion retried). Every record saved in an entry of month M has its 97-day bound at or after it.
- **The deletion plan** (:func:`plan`): which ``eval-replay-`` entries the deletion job on ``main`` deletes, from the
  entry list, one clock reading and the run's month key. Only ``main``'s entries decide what is kept.

    python3 ops/ci/eval_replay_cache.py --repo OWNER/NAME

lists the repository's ``eval-replay-`` cache entries (``GITHUB_TOKEN``, ``actions: write``, from the environment; the
run's month key from ``EVAL_REPLAY_KEY``), deletes the planned ones by id, and fails on a late deletion, a key it cannot
place on ``main``, or a delete that failed. Standard library only; it runs on the runner's own Python (3.12).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

PREFIX = "eval-replay-"
PARTIAL_SEPARATOR = "-partial-"
MAIN = "refs/heads/main"
SEED_WINDOW = timedelta(days=7)
DELETION_CADENCE = timedelta(days=1)  # the schedule's daily run on `main` (04:53 UTC)
DELETION_MARGIN = timedelta(days=2)  # one delayed or dropped scheduled run, and one failed deletion retried
API = "https://api.github.com"
PER_PAGE = 100
KEY_ENV = "EVAL_REPLAY_KEY"

_MONTH = re.compile(r"(?P<year>\d{4})-(?P<month>0[1-9]|1[0-2])")
_KEY = re.compile(
    re.escape(PREFIX)
    + r"(?P<manifest>[0-9a-f]{16})-(?P<vid>[A-Za-z0-9.](?:[A-Za-z0-9.-]*?[A-Za-z0-9.])?)"
    + r"-(?P<month>\d{4}-(?:0[1-9]|1[0-2]))"
    + r"(?:"
    + re.escape(PARTIAL_SEPARATOR)
    + r"(?P<run>\d+)-(?P<attempt>\d+))?"
)
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


# ---- months, the seed window and the horizon -------------------------------------------------------------------------


def _utc(instant: datetime) -> datetime:
    if instant.tzinfo is None:
        raise ValueError("a UTC instant is timezone-aware")
    return instant.astimezone(UTC)


def month_of(instant: datetime) -> str:
    """The instant's UTC month, ``YYYY-MM``."""
    return _utc(instant).strftime("%Y-%m")


def _parts(month: str) -> tuple[int, int]:
    match = _MONTH.fullmatch(month)
    if match is None:
        raise ValueError(f"month {month!r} is YYYY-MM")
    return int(match["year"]), int(match["month"])


def month_start(month: str) -> datetime:
    """The month's first instant, 00:00:00Z on day 1."""
    year, number = _parts(month)
    return datetime(year, number, 1, tzinfo=UTC)


def next_month(month: str) -> str:
    year, number = _parts(month)
    return f"{year + 1:04d}-01" if number == 12 else f"{year:04d}-{number + 1:02d}"


def previous_month(month: str) -> str:
    """January's previous month is December of the year before."""
    year, number = _parts(month)
    return f"{year - 1:04d}-12" if number == 1 else f"{year:04d}-{number - 1:02d}"


def seed_window_end(month: str) -> datetime:
    """The first instant past the month's seed window (00:00:00Z on day 8)."""
    return month_start(month) + SEED_WINDOW


def seed_allowed(instant: datetime) -> bool:
    """True in the first ``SEED_WINDOW`` of the instant's UTC month, from day 1 00:00:00Z up to day 8 00:00:00Z."""
    month = month_of(instant)
    return month_start(month) <= _utc(instant) < seed_window_end(month)


def horizon(month: str) -> datetime:
    """The horizon of ``month``: every record in an entry of that month has its 97-day bound at or after it."""
    return month_start(next_month(month)) + SEED_WINDOW + DELETION_CADENCE + DELETION_MARGIN


# ---- the key grammar -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Key:
    """A parsed ``eval-replay-`` key: its tuple (manifest hash prefix, ``extraction_vid``), its month, and the run id
    and attempt of a partial copy (None for a month key)."""

    manifest: str
    vid: str
    month: str
    run: int | None = None
    attempt: int | None = None

    @property
    def tuple(self) -> tuple[str, str]:
        return self.manifest, self.vid

    @property
    def partial(self) -> bool:
        return self.run is not None

    @property
    def month_key(self) -> str:
        return f"{PREFIX}{self.manifest}-{self.vid}-{self.month}"


def month_key(manifest_sha256: str, extraction_vid: str, month: str) -> str:
    """The month key of the materialized slice (§10.12 "Materialize"): one per manifest, extractor and UTC month."""
    _parts(month)
    if not re.fullmatch(r"[0-9a-f]{16,}", manifest_sha256):
        raise ValueError("the manifest hash is lower-case hex, at least 16 digits")
    vid = re.sub(r"[^A-Za-z0-9.]+", "-", extraction_vid).strip("-")
    key = f"{PREFIX}{manifest_sha256[:16]}-{vid}-{month}"
    if parse_key(key) != Key(manifest_sha256[:16], vid, month):
        raise ValueError(f"extraction_vid {extraction_vid!r} gives no key of the grammar")
    return key


def seed_key(key: str) -> str:
    """The same month key for the previous UTC month: the same manifest hash and ``extraction_vid``."""
    parsed = parse_key(key)
    if parsed is None or parsed.partial:
        raise ValueError(f"{key!r} is no month key")
    return f"{PREFIX}{parsed.manifest}-{parsed.vid}-{previous_month(parsed.month)}"


def parse_key(key: str) -> Key | None:
    """The key's parts, or None when it is not a key of the grammar."""
    match = _KEY.fullmatch(key)
    if match is None:
        return None
    run, attempt = match["run"], match["attempt"]
    return Key(match["manifest"], match["vid"], match["month"],
               None if run is None else int(run), None if attempt is None else int(attempt))  # fmt: skip


# ---- the deletion plan (the tested function) -------------------------------------------------------------------------


@dataclass(frozen=True)
class CacheEntry:
    """One Actions cache entry, as GitHub's list gives it."""

    id: int
    key: str
    ref: str
    created_at: datetime


@dataclass(frozen=True)
class Deletion:
    entry: CacheEntry
    reason: str
    late_past: datetime | None = None  # the horizon this entry's month passed before the deletion (rule d)


@dataclass(frozen=True)
class Plan:
    deletions: tuple[Deletion, ...]
    errors: tuple[str, ...]  # keys on `main` the plan cannot place (rules c and e): the job fails, the operator acts
    warnings: tuple[str, ...]  # the same on other refs: named only

    @property
    def late(self) -> tuple[Deletion, ...]:
        return tuple(d for d in self.deletions if d.late_past is not None)

    @property
    def failed(self) -> bool:
        return bool(self.errors or self.late)


def _newest(entries: Iterable[CacheEntry]) -> CacheEntry | None:
    return max(entries, key=lambda e: (e.created_at, e.id), default=None)


def plan(entries: Iterable[CacheEntry], now: datetime, current_key: str) -> Plan:  # noqa: PLR0912 -- one branch a rule
    """The entries to delete at ``now``, given the list and the run's month key (``current_key``; anything that is not
    a month key of ``now``'s month reads as empty).

    Let M be ``now``'s UTC month and W the end of M's seed window. "M is complete" means ``main`` holds an entry whose
    key is ``current_key``. Only ``main``'s entries decide what is kept; other refs' entries are deleted only under
    rule a.

    a. Earlier months: when M is complete, or at or after W, every entry of a month before M is deleted. Before then,
       months before M-1 are deleted, and of M-1 each tuple keeps only what the seed restore reads on ``main``: its
       month key, else its newest partial (by ``created_at``).
    b. M's superseded partials on ``main``: all of a tuple's partials once its month key exists, else all but the
       newest.
    c. A key outside the grammar is never deleted: an error on ``main``, a warning on another ref.
    d. A deletion of month L found at or after L's horizon is late: still deleted, and reported.
    e. A key of a month after M is treated as c treats a key outside the grammar."""
    now = _utc(now)
    month = month_of(now)
    previous = previous_month(month)
    current = parse_key(current_key)
    if current is not None and (current.partial or current.month != month):
        current = None
    listed = [e for e in entries if e.key.startswith(PREFIX)]
    complete = current is not None and any(e.key == current.month_key and e.ref == MAIN for e in listed)
    window_closed = now >= seed_window_end(month)

    deletions: list[Deletion] = []
    errors: list[str] = []
    warnings: list[str] = []
    parsed: list[tuple[CacheEntry, Key]] = []
    for entry in listed:
        key = parse_key(entry.key)
        if key is None or key.month > month:
            what = "does not parse under the key grammar" if key is None else f"names a month after {month}"
            line = f"{entry.key} ({entry.ref}) {what}: not deleted"
            (errors if entry.ref == MAIN else warnings).append(line)
            continue
        parsed.append((entry, key))

    # Rule a's seed-readable entries of M-1, and rule b's newest partials of M: read from main's entries only.
    keep: set[int] = set()
    for wanted_month in (previous, month):
        on_main = [(e, k) for e, k in parsed if k.month == wanted_month and e.ref == MAIN]
        for group in {k.tuple for _e, k in on_main}:
            mine = [(e, k) for e, k in on_main if k.tuple == group]
            month_keys = [e for e, k in mine if not k.partial]
            if month_keys:
                keep.update(e.id for e in month_keys)
            else:
                newest = _newest(e for e, _k in mine)
                if newest is not None:
                    keep.add(newest.id)

    for entry, key in parsed:
        if key.month < month:
            if complete or window_closed:
                reason = f"{key.month} is before {month} ({'complete' if complete else 'its seed window closed'})"
            elif key.month < previous:
                reason = f"{key.month} is before {previous}, the only month a seed is read from"
            elif entry.id in keep:
                continue
            else:
                reason = f"{previous} keeps only main's seed-readable entry"
            late = horizon(key.month) if now >= horizon(key.month) else None
            deletions.append(Deletion(entry, reason, late))
        elif entry.ref == MAIN and key.partial and entry.id not in keep:
            by = "its month key" if _has_month_key(parsed, key) else "a newer partial"
            deletions.append(Deletion(entry, f"superseded in {month} by {by}"))
    return Plan(tuple(deletions), tuple(errors), tuple(warnings))


def _has_month_key(parsed: Sequence[tuple[CacheEntry, Key]], partial: Key) -> bool:
    return any(e.ref == MAIN and not k.partial and k.tuple == partial.tuple and k.month == partial.month
               for e, k in parsed)  # fmt: skip


# ---- the command -----------------------------------------------------------------------------------------------------

Transport = Callable[[str, str], tuple[int, Any]]  # (method, url) -> (status, parsed JSON body or None)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused (answered as its own status), so the token never follows one off ``api.github.com``."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def github_transport(token: str) -> Transport:
    """Requests to ``api.github.com`` only, with the token in a header (never printed), never following a redirect."""

    def send(method: str, url: str) -> tuple[int, Any]:
        if not url.startswith(API + "/"):
            raise ValueError(f"refusing a non-GitHub-API URL: {url}")
        request = urllib.request.Request(  # noqa: S310 - the scheme and host are fixed above
            url,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with _OPENER.open(request, timeout=30) as response:
                body = response.read()
                return response.status, json.loads(body) if body else None
        except urllib.error.HTTPError as error:
            return error.code, None

    return send


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def list_entries(send: Transport, repo: str) -> list[CacheEntry]:
    """Every ``eval-replay-`` entry of every ref, across all pages, oldest first (``created_at`` is stable while the
    list is paged; the default order, last access, moves under a concurrent restore)."""
    base = f"{API}/repos/{repo}/actions/caches?" + urllib.parse.urlencode(
        {"key": PREFIX, "sort": "created_at", "direction": "asc", "per_page": PER_PAGE}
    )
    seen: dict[int, CacheEntry] = {}
    page = 1
    while True:
        status, body = send("GET", f"{base}&page={page}")
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(f"listing the caches answered {status}")
        items = body.get("actions_caches") or []
        for item in items:
            key = str(item["key"])
            if key.startswith(PREFIX):
                seen[int(item["id"])] = CacheEntry(int(item["id"]), key, str(item["ref"]), _time(item["created_at"]))
        if len(items) < PER_PAGE:
            return list(seen.values())
        page += 1


def _escape(text: str) -> str:
    """A value inside a workflow command (GitHub's escaping of ``%``, CR and LF), so a key cannot start a command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _lines(result: Plan, deleted: Sequence[str], failures: Sequence[str]) -> Iterator[str]:
    for deletion in result.deletions:
        if deletion.late_past is not None:
            done = "deleted late" if deletion.entry.key in deleted else "late, and its delete failed"
            yield (f"::error title=eval-replay cache::{_escape(deletion.entry.key)} ({_escape(deletion.entry.ref)}) "
                   f"{done}: past its month's horizon {deletion.late_past:%Y-%m-%dT%H:%M:%SZ}")  # fmt: skip
    for line in result.errors:
        yield f"::error title=eval-replay cache::{_escape(line)}"
    for line in result.warnings:
        yield f"::warning title=eval-replay cache::{_escape(line)}"
    for line in failures:
        yield f"::error title=eval-replay cache::{_escape(line)}"


def run(send: Transport, repo: str, now: datetime, current_key: str) -> tuple[Plan, list[str], list[str]]:
    """List, plan and delete. Returns the plan, the keys deleted (or already gone) and the failed deletions."""
    result = plan(list_entries(send, repo), now, current_key)
    deleted: list[str] = []
    failures: list[str] = []
    for deletion in result.deletions:
        try:
            status, _body = send("DELETE", f"{API}/repos/{repo}/actions/caches/{deletion.entry.id}")
        except Exception as error:  # any failure of one delete: report it, try the rest, retry next run
            status, failure = 0, type(error).__name__
        else:
            failure = f"HTTP {status}"
        if status in (204, 404):  # 404: already gone
            deleted.append(deletion.entry.key)
            gone = " (already gone)" if status == 404 else ""
            where = f"{_escape(deletion.entry.key)} ({_escape(deletion.entry.ref)})"
            print(f"::notice title=eval-replay cache::deleted {where}: {deletion.reason}{gone}")
        else:
            failures.append(f"{deletion.entry.key} ({deletion.entry.ref}): delete failed, {failure}; retried next run")
    return result, deleted, failures


def main(argv: list[str] | None = None, now: datetime | None = None, send: Transport | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    args = parser.parse_args(argv)
    if not _REPO.fullmatch(args.repo):
        print(f"eval-replay cache: --repo {args.repo!r} is not OWNER/NAME", file=sys.stderr)
        return 2
    raw = os.environ.get(KEY_ENV, "")
    parsed = parse_key(raw)
    current = raw if parsed is not None and not parsed.partial else ""  # untrusted input: a month key, or empty
    if send is None:
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token:
            print("eval-replay cache: GITHUB_TOKEN is not set", file=sys.stderr)
            return 2
        send = github_transport(token)
    # The one wall-clock read here: CI tooling outside es/, so the clock lint does not apply (spec §11.3 scopes es/).
    instant = now if now is not None else datetime.now(UTC)
    try:
        result, deleted, failures = run(send, args.repo, instant, current)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:  # the list failed: nothing planned
        print(f"::error title=eval-replay cache::listing the caches failed ({_escape(str(error))}); retried next run")
        return 1
    for line in _lines(result, deleted, failures):
        print(line)
    month = month_of(instant)
    summary = (f"eval-replay cache, {instant:%Y-%m-%dT%H:%M:%SZ} (month {month}, run key "
               f"{current or 'none'}): **{len(deleted)}** deleted of {len(result.deletions)} planned, "
               f"{len(result.late)} late, {len(failures)} failed, {len(result.errors)} unplaced on main, "
               f"{len(result.warnings)} named on other refs")  # fmt: skip
    print(summary)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(summary + "\n")
    return 1 if result.failed or failures else 0


if __name__ == "__main__":
    sys.exit(main())
