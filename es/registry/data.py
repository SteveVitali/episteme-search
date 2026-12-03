"""Registry files: parsing and the load refusals (spec Part 02 §2.4 "Loading", Part 03 §3.5.2; REQ-A2-01, REQ-A2-05,
REQ-C1-10, REQ-C3-21).

A registry version is a committed CSV file under ``data/registry/`` (``us-outlets-v<n>.csv``; version 1 is
``docs/research/data/us-outlets.csv`` byte for byte). This module is pure: it reads bytes and returns rows or refuses;
``es.registry.loader`` writes them. The refusals:

1. the whole file, when a row has no explicit ``rights_class`` (or ``in_scope``, or ``scope``: §3.5.2 "each row states
   scope, rights_class and in_scope explicitly"), an unknown ``scope``, a duplicate domain, or an in-scope domain that
   version 1 does not have in scope (Q-51: the 426 rows never grow);
2. a row that loosens the current one (``metadata_only`` to ``llm_input_ok``, or ``in_scope`` from no to yes). Such a
   row refuses the whole load, so a stored registry version is always exactly its file (ADR-005).

A row's stored class is the most restrictive of its explicit class and what its robots evidence gives
(``es.ingest.signals.registry_evidence_class``): evidence can only tighten it (REQ-A2-05; ADR-005).
"""

from __future__ import annotations

import csv
import enum
import hashlib
import io
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from es.domain.rights import RightsClass
from es.ingest.rights import OutletRights
from es.ingest.signals import registry_evidence_class, registry_signals

__all__ = [
    "COLUMNS",
    "REGISTRY_DIR",
    "CurrentOutlet",
    "OutletScope",
    "RegistryFile",
    "RegistryRefusedError",
    "Row",
    "check_no_loosening",
    "parse_registry",
    "read_registry",
    "registry_path",
]

REGISTRY_DIR = Path(__file__).resolve().parents[2] / "data" / "registry"

# The file's columns, in order. The loader maps those with an ``outlets`` column of the same meaning; the sample
# statistics (cc_news_docs_in_sample, the three share columns) and notes stay in the file.
COLUMNS: tuple[str, ...] = (
    "domain",
    "outlet_name",
    "scope",
    "language",
    "in_scope",
    "exclusion_reason",
    "entry_source",
    "cc_news_docs_in_sample",
    "rights_class",
    "rights_evidence",
    "robots_state",
    "robots_checked_at",
    "ccbot_disallowed",
    "ai_crawlers_disallowed",
    "content_signal",
    "rsl_license",
    "wire_share_in_sample",
    "paywall_share_in_sample",
    "tdm_reservation_pages_in_sample",
    "notes",
)


class OutletScope(enum.StrEnum):
    """0001 ``outlet_scope``."""

    NATIONAL = "national"
    STATE = "state"
    LOCAL = "local"
    WIRE = "wire"
    GOVERNMENT = "government"


class RegistryRefusedError(ValueError):
    """The loader refuses the file. ``problems`` lists every reason found (one line each)."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("registry refused: " + "; ".join(self.problems))


@dataclass(frozen=True, slots=True)
class Row:
    """One registry row, mapped to ``outlets``' columns."""

    domain: str
    name: str
    scope: OutletScope
    language: str
    in_scope: bool
    exclusion_reason: str | None
    entry_source: str
    explicit_class: RightsClass
    rights_evidence: str
    robots_state: str | None
    robots_checked_at: datetime | None
    ccbot_disallowed: str | None
    ai_crawlers_disallowed: tuple[str, ...]
    content_signal: str | None
    rsl_license: str | None

    @property
    def rights_class(self) -> RightsClass:
        """The stored class: the explicit class, tightened by the robots evidence (never loosened)."""
        evidence = registry_evidence_class(self.content_signal, self.rsl_license)
        if RightsClass.METADATA_ONLY in (self.explicit_class, evidence):
            return RightsClass.METADATA_ONLY
        return RightsClass.LLM_INPUT_OK

    @property
    def crawl_blocked(self) -> bool:
        """§2.4: ``crawl_blocked`` is true exactly when ``ccbot_disallowed`` is ``yes``."""
        return self.ccbot_disallowed == "yes"

    def outlet_rights(
        self,
        registry_version: int,
        loaded_at: datetime,
        *,
        crawl_blocked: bool | None = None,
        summary_disabled: bool = False,
        blurb_off: bool = False,
    ) -> OutletRights:
        """The resolver's view of this row at ``registry_version``. The registry signals are observed at
        ``robots_checked_at``, or at the version's load time for a row whose robots file was never read. The flags
        default to the file's (``crawl_blocked``) and to unset (the operator flags, which no file carries)."""
        at = self.robots_checked_at or loaded_at
        return OutletRights(
            domain=self.domain,
            registry_version=registry_version,
            rights_class=self.rights_class,
            in_scope=self.in_scope,
            crawl_blocked=self.crawl_blocked if crawl_blocked is None else crawl_blocked,
            summary_disabled=summary_disabled,
            blurb_off=blurb_off,
            signals=tuple(
                registry_signals(
                    rights_class=self.rights_class,
                    ccbot_disallowed=self.ccbot_disallowed,
                    ai_crawlers_disallowed=self.ai_crawlers_disallowed,
                    content_signal=self.content_signal,
                    rsl_license=self.rsl_license,
                    at=at,
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class RegistryFile:
    version: int
    sha256: bytes
    rows: tuple[Row, ...]

    def by_domain(self) -> dict[str, Row]:
        return {r.domain: r for r in self.rows}

    @property
    def in_scope_domains(self) -> frozenset[str]:
        return frozenset(r.domain for r in self.rows if r.in_scope)


def _opt(value: str) -> str | None:
    v = value.strip()
    return v or None


_YES_NO = {"yes": True, "no": False}


def _parse_row(n: int, raw: Mapping[str, str], problems: list[str]) -> Row | None:
    where = f"row {n} ({raw.get('domain', '').strip() or '?'})"
    before = len(problems)
    domain = raw["domain"].strip()
    if not domain:
        problems.append(f"{where}: no domain")
    elif domain != domain.lower().rstrip(".") or any(c.isspace() for c in domain):
        # One spelling per host, so the duplicate check and the database's case-sensitive key agree with the matcher.
        problems.append(f"{where}: domain must be lower case without a trailing dot")
    try:
        explicit = RightsClass(raw["rights_class"].strip())
    except ValueError:
        problems.append(f"{where}: no explicit rights_class ({raw['rights_class']!r})")
        explicit = RightsClass.METADATA_ONLY
    try:
        scope = OutletScope(raw["scope"].strip())
    except ValueError:
        problems.append(f"{where}: unknown scope {raw['scope']!r}")
        scope = OutletScope.NATIONAL
    in_scope = _YES_NO.get(raw["in_scope"].strip())
    if in_scope is None:
        problems.append(f"{where}: in_scope must be yes or no ({raw['in_scope']!r})")
    name, language = raw["outlet_name"].strip(), raw["language"].strip()
    if not name or not language:
        problems.append(f"{where}: outlet_name and language are required")
    checked = _opt(raw["robots_checked_at"])
    checked_at = None
    if checked:
        try:
            checked_at = datetime.fromisoformat(checked)
        except ValueError:
            problems.append(f"{where}: robots_checked_at is not an ISO-8601 time ({checked!r})")
        else:
            if checked_at.tzinfo is None:
                problems.append(f"{where}: robots_checked_at has no time zone ({checked!r})")
                checked_at = None
    if len(problems) > before:
        return None
    return Row(
        domain=domain,
        name=name,
        scope=scope,
        language=language,
        in_scope=bool(in_scope),
        exclusion_reason=_opt(raw["exclusion_reason"]),
        entry_source=raw["entry_source"].strip(),
        explicit_class=explicit,
        rights_evidence=raw["rights_evidence"].strip(),
        robots_state=_opt(raw["robots_state"]),
        robots_checked_at=checked_at,
        ccbot_disallowed=_opt(raw["ccbot_disallowed"]),
        ai_crawlers_disallowed=tuple(a.strip() for a in raw["ai_crawlers_disallowed"].split(";") if a.strip()),
        content_signal=_opt(raw["content_signal"]),
        rsl_license=_opt(raw["rsl_license"]),
    )


def parse_registry(data: bytes, version: int, *, baseline_in_scope: frozenset[str] | None) -> RegistryFile:
    """Parse and check one registry file (refusal 1). ``baseline_in_scope`` is version 1's in-scope set; None when
    ``data`` is version 1 itself."""
    if version < 1:
        raise RegistryRefusedError([f"registry version must be positive ({version})"])
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RegistryRefusedError([f"not UTF-8 ({exc.reason})"]) from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if tuple(reader.fieldnames or ()) != COLUMNS:
        raise RegistryRefusedError([f"header is not the registry's {len(COLUMNS)} columns: {reader.fieldnames}"])
    problems: list[str] = []
    rows: list[Row] = []
    seen: set[str] = set()
    for n, raw in enumerate(reader, start=2):
        if None in raw or any(v is None for v in raw.values()):
            problems.append(f"row {n}: wrong number of fields")
            continue
        row = _parse_row(n, raw, problems)
        if row is None:
            continue
        if row.domain in seen:
            problems.append(f"row {n} ({row.domain}): duplicate domain")
        seen.add(row.domain)
        rows.append(row)
    if not rows and not problems:
        problems.append("no rows")
    baseline = baseline_in_scope if baseline_in_scope is not None else frozenset(r.domain for r in rows if r.in_scope)
    problems += [
        f"{r.domain}: in scope, but not in scope in version 1 (Q-51)"
        for r in rows
        if r.in_scope and r.domain not in baseline
    ]
    if problems:
        raise RegistryRefusedError(problems)
    return RegistryFile(version, hashlib.sha256(data).digest(), tuple(rows))


def registry_path(version: int, directory: Path = REGISTRY_DIR) -> Path:
    return directory / f"us-outlets-v{version}.csv"


def read_registry(version: int, directory: Path = REGISTRY_DIR) -> RegistryFile:
    """Read and check a committed registry version (version 1's in-scope set is the baseline of every later one)."""
    baseline = None if version == 1 else read_registry(1, directory).in_scope_domains
    return parse_registry(registry_path(version, directory).read_bytes(), version, baseline_in_scope=baseline)


@dataclass(frozen=True, slots=True)
class CurrentOutlet:
    """The stored state of an outlet that a new version is compared with."""

    domain: str
    rights_class: RightsClass
    in_scope: bool


def check_no_loosening(current: Mapping[str, CurrentOutlet], registry: RegistryFile) -> None:
    """Refusal 2: a version may only deny or tighten (S-34)."""
    problems: list[str] = []
    for row in registry.rows:
        now = current.get(row.domain)
        if now is None:
            continue
        if now.rights_class is RightsClass.METADATA_ONLY and row.rights_class is RightsClass.LLM_INPUT_OK:
            problems.append(f"{row.domain}: loosens metadata_only to llm_input_ok")
        if not now.in_scope and row.in_scope:
            problems.append(f"{row.domain}: loosens in_scope from no to yes")
    if problems:
        raise RegistryRefusedError(problems)
