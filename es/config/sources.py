"""The one reader of ``config/sources.toml`` and the start-up check of ``sources.episteme.enabled`` (spec Part 11
§11.12; REQ-C1-21, REQ-E1-15).

``enabled`` (default false) is refused unless ``contract_version`` (E-2's published contract) and ``fixture_sha256``
(E-5's recorded fixture) are both set and the hash equals the SHA-256 of the committed fixture. The worker runs
``check_sources`` before it starts and exits on ``SourcesConfigError``. With no E-5 fixture committed, enabling
adapter 2 is always refused.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = ["ROOT", "SOURCES_FILE", "EpistemeSettings", "SourcesConfigError", "check_sources", "load_sources"]

ROOT = Path(__file__).resolve().parents[2]
SOURCES_FILE = ROOT / "config" / "sources.toml"
_KEYS = {"enabled", "contract_version", "fixture_sha256", "fixture"}


class SourcesConfigError(ValueError):
    """The sources configuration is malformed, or enables adapter 2 without its prerequisites."""


@dataclass(frozen=True)
class EpistemeSettings:
    enabled: bool = False
    contract_version: str | None = None
    fixture_sha256: str | None = None
    fixture: str | None = None


def load_sources(path: Path = SOURCES_FILE) -> EpistemeSettings:
    with path.open("rb") as handle:
        data: dict[str, Any] = tomllib.load(handle)
    episteme = data.get("sources", {}).get("episteme", {})
    if set(data) - {"sources"} or set(data.get("sources", {})) - {"episteme"} or set(episteme) - _KEYS:
        raise SourcesConfigError(f"{path.name}: only [sources.episteme] with {sorted(_KEYS)} is allowed")
    if not isinstance(episteme.get("enabled", False), bool):
        raise SourcesConfigError(f"{path.name}: sources.episteme.enabled must be true or false")
    return EpistemeSettings(
        enabled=episteme.get("enabled", False),
        contract_version=episteme.get("contract_version") or None,
        fixture_sha256=episteme.get("fixture_sha256") or None,
        fixture=episteme.get("fixture") or None,
    )


def check_sources(settings: EpistemeSettings, root: Path = ROOT) -> None:
    """§11.12's start-up rule. Disabled: nothing to check."""
    if not settings.enabled:
        return
    if not settings.contract_version or not settings.fixture_sha256:
        raise SourcesConfigError(
            "sources.episteme.enabled needs sources.episteme.contract_version (E-2) and fixture_sha256 (E-5)"
        )
    fixture = root / (settings.fixture or "")
    if not settings.fixture or not fixture.is_file():
        raise SourcesConfigError("sources.episteme.enabled: E-5's fixture is not committed")
    actual = hashlib.sha256(fixture.read_bytes()).hexdigest()
    if actual != settings.fixture_sha256.lower():
        raise SourcesConfigError("sources.episteme.fixture_sha256 does not match the committed fixture")
