"""The es.domain types (M0.4 deliverable 1): 0001's enum names, §3.12's fields, aware times."""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from es.domain import observation, rights
from es.registry.data import OutletScope

MIGRATION = (Path(__file__).resolve().parents[2] / "es" / "db" / "migrations" / "0001_init.sql").read_text()


def enum_labels(name: str) -> list[str]:
    match = re.search(rf"CREATE TYPE {name} AS ENUM \(([^)]*)\)", MIGRATION, re.DOTALL)
    assert match, name
    return re.findall(r"'([^']+)'", match.group(1))


@pytest.mark.parametrize(
    ("enum_type", "sql_name"),
    [
        (rights.ContentClass, "content_class"),
        (rights.TeaserReason, "teaser_reason"),
        (rights.AiInput, "ai_input_value"),
        (rights.AiInputBasis, "ai_input_basis"),
        (rights.RightsClass, "rights_class"),
        (rights.SuppressionScope, "supp_scope"),
        (rights.SuppressionEffect, "supp_effect"),
        (rights.SuppressionBasis, "supp_basis"),
        (OutletScope, "outlet_scope"),
    ],
)
def test_enums_carry_0001s_labels_in_order(enum_type: type, sql_name: str) -> None:
    assert [m.value for m in enum_type] == enum_labels(sql_name)  # type: ignore[attr-defined]


def test_observation_and_tombstone_fields_are_section_3_12s() -> None:
    assert [f.name for f in dataclasses.fields(observation.Observation)] == [
        "origin", "fetched_url", "canonical_url", "host", "title", "authors", "section", "language",
        "published_at", "published_at_basis", "published_at_evidence", "modified_at", "crawled_at",
        "description", "snippet_directive", "body_text", "access", "wire_markers", "page_signals",
        "supplied_rights", "supplied_document_id", "supplied_fingerprints",
    ]  # fmt: skip
    assert [f.name for f in dataclasses.fields(observation.Tombstone)] == ["origin", "document_id", "url_key", "reason"]
    assert [f.name for f in dataclasses.fields(observation.Origin)] == ["adapter_id", "origin_ref", "source_seq"]
    assert [f.name for f in dataclasses.fields(observation.Fingerprints)] == ["body_sha256", "simhash64"]


def test_the_types_are_frozen() -> None:
    origin = observation.Origin(1, ("crawl-data/CC-NEWS/x.warc.gz", 0), 0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        origin.source_seq = 2  # type: ignore[misc]


def test_rights_block_requires_an_aware_time() -> None:
    rights.RightsBlock(rights.AiInput.DENY, teaser_only=False, observed_at=datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="timezone"):
        rights.RightsBlock(rights.AiInput.DENY, teaser_only=False, observed_at=datetime(2026, 1, 1))  # noqa: DTZ001
