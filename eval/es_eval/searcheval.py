"""The search evaluation run's steps on S1 (spec Part 10 §10.6 to §10.8; REQ-D3-01, REQ-D3-03; M1.9, ADR-028).

M1.8b ships the tools (``es_eval.drafting``, ``es_eval.golden``, ``es_eval.reference``); this module drives them on the
built snapshot:

- :func:`anchor_candidates` reads S1's LLM-eligible documents as drafting anchors: the outlet (its registry domain and
  scope class: local, state or national), the S1 day of the publication date (a document published outside S1's 21
  days is no anchor), and a topic from the URL's section (:func:`topic_of`), which the 25% topic cap reads.
- ``es-eval draft gs-t`` draws GS-T's anchors (``drafting.draw_anchors``, about 1.6 drafts a kept item), plans their
  styles and asks Luna for one draft each, one session a style, every call through the vendor gate and the stop rule.
  The drafts are written as a golden file at stage ``draft`` (:func:`draft_items`), so the validator reads them and
  pass 2 rebuilds them (:func:`drafts_from_items`) to keep what the Opus review accepted or edited.
- ``es-eval review export`` writes the GS-T draft-review packets for ``es-eval label`` (outside git).
- ``es-eval determinism`` runs a seeded sample of S1 headlines through the product's search pipeline twice at S1's
  watermark and compares the ranked ids (REQ-D3-01 "two runs give identical ranked ids"); the queries are read at run
  time and never written anywhere.

Article text is read only through ``es_eval.audit`` and sent only to the drafter; nothing here writes it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from psycopg_pool import AsyncConnectionPool

from es_eval import golden
from es_eval.drafting import Anchor, Draft
from es_eval.s1 import S1_DAYS

__all__ = [
    "DRAFT_PROMPTS",
    "GS_T_STYLES",
    "Determinism",
    "anchor_candidates",
    "draft_items",
    "drafts_from_items",
    "golden_header",
    "manifest_digest",
    "run_twice",
    "s1_day",
    "topic_of",
    "write_golden",
]

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
GS_T_STYLES = ("keyword", "entity", "question", "agent")
DRAFT_PROMPTS = {style: f"draft-gs-t-{style}-1" for style in GS_T_STYLES}
REVIEW_PROMPT = "review-gs-t-1"
SNAPSHOT = "S1"
_SEGMENT = re.compile(r"[a-z][a-z0-9-]{1,30}")
_DATED = re.compile(r"(19|20)\d\d|\d{1,2}")

type Conn = psycopg.Connection[Any]


def topic_of(url_key: str) -> str:
    """A document's topic tag: the first section of its URL path that is a word (``/sports/…`` → ``topic:sports``),
    skipping date and number segments and the last segment (the slug); ``topic:none`` when there is none."""
    path = urlsplit(f"//{url_key}").path
    segments = [s.lower() for s in path.split("/") if s][:-1]
    for segment in segments:
        if _DATED.fullmatch(segment):
            continue
        if _SEGMENT.fullmatch(segment) and not segment.endswith("-"):
            return f"topic:{segment}"
    return "topic:none"


def s1_day(published_at: datetime, first_day: date) -> int | None:
    """The S1 day (1 to 21) of a publication instant, or None outside S1's days."""
    day = (published_at.date() - first_day).days + 1
    return day if 1 <= day <= S1_DAYS else None


_CANDIDATES = """
SELECT d.document_id, d.url_key, o.domain, o.scope::text, d.published_at
  FROM llm_eligible_documents d JOIN outlets o USING (outlet_id)
 WHERE d.ingest_seq <= %(watermark)s AND o.scope IN ('local', 'state', 'national')
 ORDER BY d.url_key
"""


def anchor_candidates(conn: Conn, first_day: date, watermark: int) -> tuple[list[Anchor], dict[str, UUID]]:
    """S1's drafting anchors (§10.7 "Anchors": LLM-eligible documents only) and their document ids by ``url_key``."""
    anchors: list[Anchor] = []
    ids: dict[str, UUID] = {}
    for document_id, url_key, outlet, scope, published in conn.execute(_CANDIDATES, {"watermark": watermark}):
        day = s1_day(published, first_day)
        if day is None:
            continue
        anchors.append(Anchor(url_key, outlet, scope, day, topic_of(url_key)))
        ids[url_key] = document_id
    return anchors, ids


def manifest_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def golden_header(
    set_name: str, stage: str, manifest_sha256: str, first_day: date, *, labelled: bool
) -> dict[str, Any]:
    header: dict[str, Any] = {
        "kind": "header", "schema": golden.SCHEMA, "set": set_name, "version": 1, "snapshot": SNAPSHOT,
        "manifest_sha256": manifest_sha256, "s1_first_day": first_day.isoformat(), "stage": stage,
    }  # fmt: skip
    if labelled:
        header["banner"] = golden.BANNER
    return header


def write_golden(path: Path, header: Mapping[str, Any], items: Iterable[Mapping[str, Any]]) -> None:
    lines = [json.dumps(header, sort_keys=True, ensure_ascii=False)]
    lines += [json.dumps(item, sort_keys=True, ensure_ascii=False) for item in items]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _as_of(value: Any, fallback: date) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return fallback.isoformat()


def draft_items(drafts: Sequence[Draft], first_day: date, labelled_at: str) -> list[dict[str, Any]]:
    """GS-T drafts as golden items at stage ``draft``: the drafter's query and narrative, the anchor's fields, the
    planned style and the topic as tags. An ``as_of`` that is not a date reads as the anchor's date."""
    items = []
    for d in drafts:
        anchor_date = first_day + timedelta(days=d.anchor.day - 1)
        tags = {*d.output.get("tags", ()), d.anchor.topic, f"style:{d.output['style']}"}
        items.append({
            "item_id": d.draft_id, "set": d.set_name, "text": d.output["query"], "narrative": d.output["narrative"],
            "as_of": _as_of(d.output.get("as_of"), anchor_date), "anchors": [d.anchor.url_key],
            "anchor_outlet": d.anchor.outlet, "anchor_scope": d.anchor.scope, "anchor_date": anchor_date.isoformat(),
            "tags": sorted(tags), "split": d.split, "labeler": d.labeler, "provisional": True, "labels": {},
            "labelled_at": labelled_at,
        })  # fmt: skip
    return sorted(items, key=lambda item: str(item["item_id"]))


def drafts_from_items(items: Iterable[Mapping[str, Any]], first_day: date) -> list[Draft]:
    """The drafts again from a draft file (the inverse of :func:`draft_items`), for ``drafting.kept_items``."""
    drafts = []
    for item in items:
        tags = list(item["tags"])
        topic = next((t for t in tags if t.startswith("topic:")), "topic:none")
        style = next(t.split(":", 1)[1] for t in tags if t.startswith("style:"))
        day = (date.fromisoformat(item["anchor_date"]) - first_day).days + 1
        anchor = Anchor(item["anchors"][0], item["anchor_outlet"], item["anchor_scope"], day, topic)
        output = {"query": item["text"], "narrative": item["narrative"], "as_of": item["as_of"], "style": style,
                  "tags": [t for t in tags if ":" not in t]}  # fmt: skip
        drafts.append(Draft(item["item_id"], item["set"], anchor, item["split"], output, item["labeler"]))
    return drafts


# ---- REQ-D3-01: two runs give identical ranked ids ------------------------------------------------------------


@dataclass(frozen=True)
class Determinism:
    mode: str
    rerank: bool
    queries: int
    identical: int
    served: Mapping[str, int]
    voyage_calls: Mapping[str, int]
    voyage_tokens: int

    @property
    def holds(self) -> bool:
        return self.identical == self.queries


_HEADLINES = """
SELECT d.title FROM listable_documents d
 WHERE d.ingest_seq <= %(watermark)s AND d.title IS NOT NULL AND length(d.title) > 20
 ORDER BY d.url_key
"""


def headline_sample(conn: Conn, watermark: int, n: int, seed: int) -> list[str]:
    """A seeded sample of S1 headlines as known-item queries, read at run time and never written (§10.6)."""
    titles = [str(row[0]) for row in conn.execute(_HEADLINES, {"watermark": watermark})]
    return random.Random(seed).sample(titles, min(n, len(titles)))  # noqa: S311 -- a seeded draw, not a secret


async def run_twice(
    dsn_api: str, queries: Sequence[str], pipeline_factory: Any, *, mode: str, rerank: bool
) -> Determinism:
    """Each query through the product's pipeline twice at the same watermark; ``identical`` counts the queries whose
    two ranked id lists are equal. ``pipeline_factory(connections, settings)`` builds the pipeline."""
    from es.config.search import load_search_settings  # noqa: PLC0415 -- the product's settings, read at run time
    from es.search.pipeline import PoolConnections, SearchRequest  # noqa: PLC0415

    settings = load_search_settings()
    settings = replace(settings, rerank=replace(settings.rerank, rerank_enabled=rerank))
    served: dict[str, int] = {}
    calls: dict[str, int] = {}
    tokens = identical = 0
    async with AsyncConnectionPool(dsn_api, min_size=2, max_size=2, kwargs={"autocommit": True}, open=False) as pool:
        await pool.wait()
        pipeline = pipeline_factory(PoolConnections(pool), settings)
        for q in queries:
            runs = [await pipeline.search(SearchRequest(q, mode=mode)) for _ in range(2)]  # type: ignore[arg-type]
            identical += runs[0].ids == runs[1].ids and runs[0].watermark == runs[1].watermark
            for result in runs:
                served[result.served] = served.get(result.served, 0) + 1
                for call in result.calls:
                    calls[str(call.feature)] = calls.get(str(call.feature), 0) + 1
                    tokens += call.tokens
    return Determinism(mode, rerank, len(queries), identical, served, calls, tokens)


def determinism(dsn_api: str, queries: Sequence[str], pipeline_factory: Any, *, mode: str, rerank: bool) -> Determinism:
    return asyncio.run(run_twice(dsn_api, queries, pipeline_factory, mode=mode, rerank=rerank))
