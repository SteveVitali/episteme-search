"""The 97-day per-copy cache (spec §11.4.4 "Locator"; Q-57; REQ-E1-05).

A copy of real third-party text (a locator fixture's record, an evaluation store's page) may exist only outside the
repository, and each copy is deleted within 97 days of its own fetch: the bound is per copy, so every cache (S1, the CI
cache, a developer's) counts its own entries from when it fetched them. Each entry records its fetch time; a read at
97 days or later is refused, and ``purge`` deletes every such entry. Nothing here is committed, backed up or uploaded.

The clock is an ``es.clock`` clock (I-12), so tests age entries on the test clock. The evaluation stores of Part 10
§10.6 (M0.9, ``es-eval cache purge``) reuse this primitive.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from es.clock import SYSTEM_CLOCK, Clock

__all__ = ["MAX_AGE", "CacheInsideRepositoryError", "CopyCache", "CopyExpiredError", "Entry", "repository_root"]

MAX_AGE = timedelta(days=97)
_CACHEDIR_TAG = "Signature: 8a477f597d28d172789f06886806bc55\n# episteme-search copy cache: never back up\n"
_KEY = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")
_TMP_SUFFIX = ".tmp"  # a write in progress: `.<key>.<bin|json>.<8 hex>.tmp`, never matched as an entry


class CopyExpiredError(LookupError):
    """The entry was fetched 97 days ago or more: it may not be read, only purged."""


class CacheInsideRepositoryError(ValueError):
    """A copy cache inside a git working tree (this repository or any other) is refused."""


def repository_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _inside_a_worktree(directory: Path) -> Path | None:
    for parent in (directory, *directory.parents):
        if (parent / ".git").exists():
            return parent
    return None


@dataclass(frozen=True)
class Entry:
    key: str
    fetched_at: datetime
    sha256: str
    size: int


class CopyCache:
    """Entries ``<key>.bin`` with a sidecar ``<key>.json`` (fetch time, SHA-256, size), under one directory."""

    def __init__(self, directory: Path, clock: Clock = SYSTEM_CLOCK, max_age: timedelta = MAX_AGE) -> None:
        resolved = directory.expanduser().resolve()
        worktree = _inside_a_worktree(resolved)
        if worktree is not None or resolved.is_relative_to(repository_root()):
            raise CacheInsideRepositoryError(f"a copy cache lives outside every git working tree ({worktree})")
        self.directory = resolved
        self.clock = clock
        self.max_age = max_age

    @staticmethod
    def _check_key(key: str) -> str:
        if not _KEY.fullmatch(key):
            raise ValueError(f"cache key {key!r}: lower-case letters, digits, '.', '_' and '-' only")
        return key

    def _paths(self, key: str) -> tuple[Path, Path]:
        self._check_key(key)
        return self.directory / f"{key}.bin", self.directory / f"{key}.json"

    def put(self, key: str, data: bytes) -> Entry:
        """Store a copy fetched now (an existing entry for ``key`` is replaced, and its age starts again)."""
        data_path, meta_path = self._paths(key)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        tag = self.directory / "CACHEDIR.TAG"
        if not tag.exists():  # the cache directory convention: backup tools that honour it skip the directory
            tag.write_text(_CACHEDIR_TAG, encoding="ascii")
        entry = Entry(key, self.clock.now(), hashlib.sha256(data).hexdigest(), len(data))
        meta = {"fetched_at": entry.fetched_at.isoformat(), "sha256": entry.sha256, "size": entry.size}
        # Atomic (M1.10a, ADR-040): each file is written to a temporary name in the same directory and renamed into
        # place, the data before the record. A write stopped part-way (a step's hard stop) leaves either the old
        # entry, or new data with no record or with the old record (whose SHA-256 then refuses it): never a torn file
        # that reads as a copy.
        self._replace(data_path, data)
        self._replace(meta_path, json.dumps(meta, sort_keys=True).encode("utf-8"))
        return entry

    @staticmethod
    def _replace(path: Path, data: bytes) -> None:
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}{_TMP_SUFFIX}")
        try:
            with tmp.open("wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    def entry(self, key: str) -> Entry | None:
        """The entry's record, or None when it has none or the record is unreadable (its age is then unknown, so the
        copy reads as absent and is fetched again; ``purge`` deletes it)."""
        _, meta_path = self._paths(key)
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            fetched_at = datetime.fromisoformat(meta["fetched_at"])
            if fetched_at.tzinfo is None:  # a record this cache did not write: its age cannot be compared
                return None
            return Entry(key, fetched_at, str(meta["sha256"]), int(meta["size"]))
        except OSError:  # absent, or not a readable file
            return None
        except ValueError, KeyError, TypeError:  # torn or foreign: no readable record (UnicodeDecodeError included)
            return None

    def expired(self, entry: Entry) -> bool:
        return self.clock.now() - entry.fetched_at >= self.max_age

    def get(self, key: str) -> bytes:
        """The copy, or ``KeyError`` when absent and ``CopyExpiredError`` at 97 days or later (``purge`` deletes it)."""
        entry = self.entry(key)
        if entry is None:
            raise KeyError(key)
        if self.expired(entry):
            raise CopyExpiredError(f"{key}: fetched {entry.fetched_at.isoformat()}, at or past the 97-day bound")
        data_path, _ = self._paths(key)
        data = data_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != entry.sha256:
            raise KeyError(f"{key}: the copy does not match its recorded SHA-256")
        return data

    def keys(self) -> list[str]:
        if not self.directory.is_dir():
            return []
        return sorted(p.stem for p in self.directory.glob("*.json"))

    def delete(self, key: str) -> None:
        for path in self._paths(key):
            path.unlink(missing_ok=True)

    def purge(self) -> list[str]:
        """Delete every entry at or past the bound, and any data file without a readable record (age unknown)."""
        removed: list[str] = []
        for key in self.keys():
            try:
                entry = self.entry(key)
            except ValueError, KeyError:
                entry = None
            if entry is None or self.expired(entry):
                self.delete(key)
                removed.append(key)
        if self.directory.is_dir():
            for orphan in self.directory.glob("*.bin"):
                if not orphan.with_suffix(".json").exists():
                    orphan.unlink()
                    removed.append(orphan.stem)
            for partial in self.directory.glob(f".*{_TMP_SUFFIX}"):  # a write stopped before its rename (age unknown)
                partial.unlink(missing_ok=True)
                removed.append(partial.name)
        return removed

    def clear(self) -> None:
        """Delete the whole cache directory."""
        if self.directory.is_dir():
            shutil.rmtree(self.directory)


def default_cache_dir(name: str) -> Path:
    """``$XDG_CACHE_HOME/episteme-search/<name>`` (or ``$HOME/.cache/...``): outside the repository."""
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "episteme-search" / name
