"""The test registry (spec §11.4.4; M0.4 owns it, ADR-005).

Every later fixture maps its hosts through this registry: synthetic outlets over reserved names only (``*.example``,
``*.test``; RFC 2606 and RFC 6761), so no fixture page imitates a real outlet (I-6). It covers a listed local, national
and government outlet, a denylisted aggregator and a non-English outlet, a ``crawl_blocked`` outlet, three
``metadata_only`` outlets (``ai-input=no``, conflicting ``Content-Signal`` lines, an RSL ``License:`` URL), a wire
outlet, an index opt-out and an outlet with only a named AI-crawler group. No row carries a robots observation time:
fixtures carry no observation dates, so the registry signals are observed at the version's load time.

The reserved TLDs are not in the Public Suffix List, so the test registry's matcher adds them as suffixes; the
production matcher never does.
"""

from __future__ import annotations

from datetime import datetime
from functools import cache
from pathlib import Path

from es.ingest.rights import OutletRights
from es.registry.data import RegistryFile, Row, parse_registry
from es.registry.hosts import HostMatcher, psl_extractor

TEST_REGISTRY_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "registry" / "test-outlets.csv"
RESERVED_SUFFIXES = ("example", "test")


@cache
def fixture_registry(version: int = 1) -> RegistryFile:
    """The test registry as registry version ``version`` (it is its own version-1 baseline)."""
    return parse_registry(TEST_REGISTRY_PATH.read_bytes(), version, baseline_in_scope=None)


def fixture_matcher(registry: RegistryFile | None = None) -> HostMatcher[Row]:
    """A host matcher over the test registry, with the reserved TLDs as public suffixes."""
    return HostMatcher((registry or fixture_registry()).by_domain(), psl_extractor(RESERVED_SUFFIXES))


def fixture_outlet(domain: str, loaded_at: datetime, version: int = 1, **flags: bool) -> OutletRights:
    """The resolver's view of one test-registry outlet."""
    return fixture_registry(version).by_domain()[domain].outlet_rights(version, loaded_at, **flags)
