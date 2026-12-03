"""Host match and the pre-filter outcome (spec Part 02 §2.4 "Host match", Part 04 §4.5; REQ-A2-01, REQ-A2-02,
REQ-A2-07).

A host resolves by exact host, then without a leading ``www.``, then by registrable domain under the Public Suffix List
snapshot that ``tldextract`` bundles, with updates off (no suffix-list URL, no cache directory: nothing is fetched or
written). No match is "unlisted". The snapshot's identity is registered in ``pipeline_versions`` (component
``public_suffix_list``) by the loader. M0.5's pre-filter calls ``HostMatcher.match`` and ``prefilter_outcome``.
"""

from __future__ import annotations

import enum
import hashlib
import importlib.resources
from collections.abc import Iterable, Mapping
from typing import Protocol

import tldextract

__all__ = [
    "PSL_COMPONENT",
    "HostMatcher",
    "PrefilterOutcome",
    "RegistryRowLike",
    "normalize_host",
    "prefilter_outcome",
    "psl_extractor",
    "psl_snapshot_version",
]

PSL_COMPONENT = "public_suffix_list"


def psl_extractor(extra_suffixes: Iterable[str] = ()) -> tldextract.TLDExtract:
    """The bundled snapshot with updates off. ``extra_suffixes`` is for the test registry only, which treats the
    reserved TLDs as suffixes so its reserved names have registrable domains (ADR-005)."""
    return tldextract.TLDExtract(
        suffix_list_urls=(), cache_dir=None, include_psl_private_domains=False, extra_suffixes=tuple(extra_suffixes)
    )


def psl_snapshot_version() -> str:
    """The snapshot's identity: the ``tldextract`` release and the SHA-256 of the bundled suffix-list file."""
    snapshot = importlib.resources.files("tldextract").joinpath(".tld_set_snapshot").read_bytes()
    return f"tldextract-{tldextract.__version__}/sha256:{hashlib.sha256(snapshot).hexdigest()}"


def normalize_host(host: str) -> str:
    """Lower case, without a trailing dot."""
    return host.strip().lower().rstrip(".")


class RegistryRowLike(Protocol):
    @property
    def in_scope(self) -> bool: ...

    @property
    def crawl_blocked(self) -> bool: ...


class HostMatcher[T]:
    """Maps a host to the registry row it belongs to, or None ("unlisted")."""

    def __init__(self, rows: Mapping[str, T], extractor: tldextract.TLDExtract | None = None) -> None:
        self._rows = {normalize_host(domain): row for domain, row in rows.items()}
        self._extract = extractor or psl_extractor()

    def match(self, host: str) -> T | None:
        h = normalize_host(host)
        if not h:
            return None
        if h in self._rows:
            return self._rows[h]
        if h.startswith("www.") and h[4:] in self._rows:
            return self._rows[h[4:]]
        registrable = self._extract(h).top_domain_under_public_suffix
        return self._rows.get(registrable) if registrable else None


class PrefilterOutcome(enum.StrEnum):
    """Part 04 §4.5's pre-filter outcomes. Only ``allowlisted`` is extracted."""

    ALLOWLISTED = "allowlisted"
    DENYLISTED = "denylisted"
    CRAWL_BLOCKED = "crawl_blocked"
    UNLISTED = "unlisted"


def prefilter_outcome(row: RegistryRowLike | None) -> PrefilterOutcome:
    """No row: unlisted. Not in scope: denylisted (scope is decided first, so an out-of-scope row whose robots evidence
    also blocks CCBot counts as denylisted; ADR-005). In scope and ``crawl_blocked``: crawl_blocked. Else
    allowlisted."""
    if row is None:
        return PrefilterOutcome.UNLISTED
    if not row.in_scope:
        return PrefilterOutcome.DENYLISTED
    if row.crawl_blocked:
        return PrefilterOutcome.CRAWL_BLOCKED
    return PrefilterOutcome.ALLOWLISTED
