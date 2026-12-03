"""A recording fake of S4 (the ``extract`` service is M0.6's): it records every capture handed to it and returns the
``Observation`` the generator authored for that URL, without parsing any HTML. Every fake records its inputs (spec
§11.4.5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from es.domain.observation import Observation, Origin
from es.domain.rights import RightsSignal
from es.registry.data import Row
from es.sources.ccnews.reader import CaptureRecord
from tests.support.warcgen import Page, pages

__all__ = ["RecordingExtractor", "observation"]

CRAWLED_AT = datetime(2026, 1, 31, 23, 50, tzinfo=UTC)  # the fixtures' synthetic capture time


def observation(
    page: Page,
    *,
    path: str = "fixture",
    offset: int = 0,
    body_text: str | None = None,
    use_body: bool = True,
    page_signals: tuple[RightsSignal, ...] = (),
    description: str | None = None,
) -> Observation:
    """The observation M0.6 would make of a generated page (its authored fields; no HTML parsed)."""
    return Observation(
        origin=Origin(1, (path, offset), 0),
        fetched_url=page.url,
        canonical_url=None,
        host=page.host,
        title=page.title,
        authors=(),
        section=None,
        language=page.lang,
        published_at=None,
        published_at_basis="crawl",
        published_at_evidence="",
        modified_at=None,
        crawled_at=CRAWLED_AT,
        description=description if description is not None else page.description,
        snippet_directive=None,
        body_text=(body_text if body_text is not None else page.body_text) if use_body else None,
        access="free",
        wire_markers=(),
        page_signals=page_signals,
        supplied_rights=None,
        supplied_document_id=None,
        supplied_fingerprints=None,
    )


@dataclass
class RecordingExtractor:
    calls: list[CaptureRecord] = field(default_factory=list)

    def __call__(self, record: CaptureRecord, row: Row) -> Observation:
        self.calls.append(record)
        return observation(pages()[record.target_uri], path=record.path, offset=record.offset)
