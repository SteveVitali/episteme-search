"""The search evaluation run's steps on S1 (spec Part 10 §10.6 to §10.8; REQ-D3-01, REQ-D3-03; M1.9, ADR-028).

M1.8b ships the tools (``es_eval.drafting``, ``es_eval.golden``, ``es_eval.reference``); this module drives them on the
built snapshot:

- :func:`anchor_candidates` reads S1's LLM-eligible documents as drafting anchors: the outlet (its registry domain and
  scope class: local, state or national), the S1 day of the publication date (a document published outside S1's 21
  days is no anchor), and a topic from the URL's section (:func:`topic_of`), which the 25% topic cap reads.
- ``es-eval draft gs-t`` draws GS-T's anchors (``drafting.draw_anchors``, about 1.6 drafts a kept item), plans their
  styles and asks Luna for one draft each, one session a style, every call through the vendor gate and the stop rule.
  The drafts are written as a golden file at stage ``draft`` (:func:`draft_items`), so the validator reads them and
  pass 2 rebuilds them (:func:`drafts_from_items`) to keep what the Opus review accepted or edited. A draft whose query
  or narrative copies its anchor's headline or a run of its words (:func:`copies_anchor`) is dropped before it is
  written, so no headline reaches git (§10.6, I-6).
- ``es-eval review`` writes the GS-T draft-review packets for ``es-eval label`` (outside git).
- ``es-eval determinism`` runs a seeded sample of S1's LLM-eligible headlines (never a denied document's, I-4)
  through the product's search pipeline twice at S1's watermark, each run on a fresh pipeline (so both embed the
  query), and compares the ranked ids (REQ-D3-01 "two runs give identical ranked ids"); the queries are read at run
  time and never written anywhere.

Article text is read only through ``es_eval.audit`` and sent only to the drafter and, in the review packets, to the
operator's Opus sessions; nothing here writes it to git.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from psycopg_pool import AsyncConnectionPool

from es_eval import drafting, golden
from es_eval.drafting import Anchor, Draft
from es_eval.s1 import S1_DAYS

__all__ = [
    "DRAFT_PROMPTS",
    "GS_T_STYLES",
    "Determinism",
    "anchor_candidates",
    "copies_anchor",
    "draft_gs_t",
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


_NOT_TOPICS = frozenset({"amp", "print", "en", "es", "article", "articles", "story", "stories", "post", "posts"})


def topic_of(url_key: str) -> str:
    """A document's topic tag: the first section of its URL path that is a word (``/sports/…`` → ``topic:sports``),
    skipping date and number segments, language and page-kind segments (``en``, ``amp``, ``story`` …) and the slug
    (the last segment left); ``topic:none`` when there is none."""
    path = urlsplit(f"//{url_key}").path
    segments = [s.lower() for s in path.split("/") if s]
    while segments and segments[-1] in _NOT_TOPICS:
        segments.pop()
    for segment in segments[:-1]:
        if _DATED.fullmatch(segment) or segment in _NOT_TOPICS:
            continue
        if _SEGMENT.fullmatch(segment) and not segment.endswith("-"):
            return f"topic:{segment}"
    return "topic:none"


def s1_day(published_at: datetime, first_day: date) -> int | None:
    """The S1 day (1 to 21) of a publication instant, or None outside S1's days."""
    day = (published_at.astimezone(UTC).date() - first_day).days + 1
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


COPY_WORDS = 8  # a run of this many of the anchor's words in a draft counts as copying it


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def copies_anchor(output: Mapping[str, Any], view: Any) -> bool:
    """Whether a draft's query or narrative holds its anchor's headline or a run of :data:`COPY_WORDS` consecutive
    words of the anchor's headline, description or body (§10.6 "No headline is committed")."""
    drafted = " ".join(_words(f"{output.get('query', '')} {output.get('narrative', '')}"))
    headline = _words(view.headline or "")
    if len(headline) >= 4 and " ".join(headline) in drafted:
        return True
    source = [*headline, "|", *_words(view.description or ""), "|", *_words(view.body or "")]
    padded = f" {drafted} "
    return any(
        "|" not in source[i : i + COPY_WORDS] and f" {' '.join(source[i : i + COPY_WORDS])} " in padded
        for i in range(len(source) - COPY_WORDS + 1)
    )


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


AS_OF_DAYS = 7  # the prompt lets the as-of date run "a few days" past the anchor


def _as_of(value: Any, anchor_date: date) -> str:
    """The drafter's as-of date, held to the anchor's date and the week after it; anything else reads as the
    anchor's date."""
    try:
        given = date.fromisoformat(str(value))
    except ValueError:
        return anchor_date.isoformat()
    return (
        given.isoformat()
        if anchor_date <= given <= anchor_date + timedelta(days=AS_OF_DAYS)
        else (anchor_date.isoformat())
    )


def draft_items(drafts: Sequence[Draft], first_day: date, labelled_at: str | Mapping[str, str]) -> list[dict[str, Any]]:
    """GS-T drafts as golden items at stage ``draft``: the drafter's query and narrative, the anchor's fields, the
    planned style and the topic as tags. An ``as_of`` that is not a date reads as the anchor's date. ``labelled_at`` is
    one instant, or each draft's by its id (a resumed run keeps the instants of the drafts it read back)."""
    items = []
    for d in drafts:
        stamp = labelled_at if isinstance(labelled_at, str) else labelled_at[d.draft_id]
        anchor_date = first_day + timedelta(days=d.anchor.day - 1)
        tags = {*d.output.get("tags", ()), d.anchor.topic, f"style:{d.output['style']}"}
        items.append({
            "item_id": d.draft_id, "set": d.set_name, "text": d.output["query"], "narrative": d.output["narrative"],
            "as_of": _as_of(d.output.get("as_of"), anchor_date), "anchors": [d.anchor.url_key],
            "anchor_outlet": d.anchor.outlet, "anchor_scope": d.anchor.scope, "anchor_date": anchor_date.isoformat(),
            "tags": sorted(tags), "split": d.split, "labeler": d.labeler, "provisional": True, "labels": {},
            "labelled_at": stamp,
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


@dataclass
class DraftingRun:
    """What ``es-eval draft gs-t`` did: the drafts kept (by id) with their instants, the drafts dropped for copying
    their anchor, and each session's report (fingerprint, calls, tokens, USD)."""

    drafts: dict[str, Draft]
    stamps: dict[str, str]
    copied: list[str]
    sessions: list[dict[str, Any]]


def _read_previous(out: Path, report: Path, header: Mapping[str, Any], first_day: date) -> DraftingRun:
    run = DraftingRun({}, {}, [], [])
    if out.exists():
        previous = golden.read_golden_file(out)
        if previous.header.get("manifest_sha256") != header["manifest_sha256"]:
            raise ValueError(f"{out} was drafted on another snapshot; move it aside to draft again")
        for item, d in zip(previous.items, drafts_from_items(previous.items, first_day), strict=True):
            run.drafts[d.draft_id], run.stamps[d.draft_id] = d, str(item["labelled_at"])
    if report.exists():
        earlier = json.loads(report.read_text(encoding="utf-8"))
        run.copied, run.sessions = list(earlier.get("copied", [])), list(earlier.get("sessions", []))
    return run


def _save(
    run: DraftingRun, out: Path, report: Path, header: Mapping[str, Any], first_day: date, *, extra: Mapping[str, Any]
) -> None:
    items = draft_items(list(run.drafts.values()), first_day, run.stamps)
    write_golden(out, {**header, **({"banner": golden.BANNER} if items else {})}, items)
    report.parent.mkdir(parents=True, exist_ok=True)
    body = {**extra, "banner": golden.BANNER, "drafts": len(run.drafts), "copied": sorted(run.copied),
            "sessions": run.sessions}  # fmt: skip
    report.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def draft_gs_t(
    planned: Sequence[tuple[Anchor, str, str]],
    views: Mapping[str, Any],
    open_style_session: Any,
    *,
    out: Path,
    report: Path,
    header: Mapping[str, Any],
    first_day: date,
    now: Any,
    words: int,
    extra: Mapping[str, Any] = {},
) -> DraftingRun:
    """GS-T's drafts, one style session at a time (``open_style_session(style, n)``), one call an anchor. The draft
    file and the report are written after every call, so a failure or an interrupt loses no paid draft, and a rerun
    drafts only the anchors without a kept or copied draft. ``header`` is the file's header without its banner."""
    run = _read_previous(out, report, header, first_day)
    for style in GS_T_STYLES:
        todo = [(a, split) for a, split, st in planned
                if st == style and drafting.draft_id("GS-T", a) not in run.drafts
                and drafting.draft_id("GS-T", a) not in run.copied]  # fmt: skip
        if not todo:
            continue
        session = open_style_session(style, len(todo))
        try:
            for anchor, split in todo:
                view = views[anchor.url_key]
                for d in drafting.draft(session, "GS-T", [(anchor, split, view)], style=style, words=words):
                    if copies_anchor(d.output, view):
                        run.copied.append(d.draft_id)
                    else:
                        run.drafts[d.draft_id], run.stamps[d.draft_id] = d, now()
                _save(run, out, report, header, first_day, extra=extra)
        finally:
            run.sessions.append({**session.report(), "style": style, "anchors": len(todo)})
            _save(run, out, report, header, first_day, extra=extra)
    return run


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
    watermarks: tuple[int, ...]
    shared_embedding: bool = False  # both runs read one query vector (the product's cache), so Voyage's own
    # call-to-call variance is outside the check (ADR-028, note of 2026-12-09)

    @property
    def holds(self) -> bool:
        """Every query's two runs gave the same ids, both in the mode asked for (a fallback to another mode is no
        evidence for this one), at one watermark."""
        return (
            self.identical == self.queries
            and dict(self.served) == {self.mode: 2 * self.queries}
            and len(set(self.watermarks)) <= 1
        )


class DeterminismStep(NamedTuple):
    mode: str
    rerank: bool
    shared: bool  # one query vector for both runs
    required: bool  # REQ-D3-01 reads it; the others are reported


# REQ-D3-01 reads lexical, and hybrid on one query vector. Hybrid with an embed in each run measures Voyage's
# call-to-call variance and rerank adds its own; both are reported, not required (ADR-029 decision 1).
DETERMINISM_PLAN: tuple[DeterminismStep, ...] = (
    DeterminismStep("lexical", rerank=False, shared=False, required=True),
    DeterminismStep("hybrid", rerank=False, shared=False, required=False),
    DeterminismStep("hybrid", rerank=False, shared=True, required=True),
    DeterminismStep("hybrid", rerank=True, shared=True, required=False),
)


def determinism_passes(runs: Sequence[Determinism], plan: Sequence[DeterminismStep], watermark: int) -> bool:
    """The check's verdict: every run read the snapshot's watermark and every required step held."""
    return all(r.watermarks == (watermark,) for r in runs) and all(
        r.holds for r, step in zip(runs, plan, strict=True) if step.required
    )


_HEADLINES = """
SELECT d.title FROM llm_eligible_documents d
 WHERE d.ingest_seq <= %(watermark)s AND d.title IS NOT NULL AND length(d.title) > 20
 ORDER BY d.url_key
"""


def headline_sample(conn: Conn, watermark: int, n: int, seed: int) -> list[str]:
    """A seeded sample of S1's LLM-eligible headlines as known-item queries, read at run time and never written
    (§10.6); a denied or teaser-only document's headline is never sent to Voyage as a query (I-4, §10.15)."""
    titles = [str(row[0]) for row in conn.execute(_HEADLINES, {"watermark": watermark})]
    return random.Random(seed).sample(titles, min(n, len(titles)))  # noqa: S311 -- a seeded draw, not a secret


async def run_twice(
    dsn_api: str,
    queries: Sequence[str],
    pipeline_factory: Any,
    *,
    mode: str,
    rerank: bool,
    share_embedding: bool = False,
) -> Determinism:
    """Each query through the product's pipeline twice; ``identical`` counts the queries whose two ranked id lists
    are equal. ``pipeline_factory(connections, settings, cache)`` builds a pipeline for each run. With
    ``share_embedding`` both pipelines get one ``QueryEmbeddingCache``, so the second run reads the first run's query
    vector (Voyage's vectors are not bit-identical call to call); otherwise ``cache`` is None and each run embeds."""
    from es.config.search import load_search_settings  # noqa: PLC0415 -- the product's settings, read at run time
    from es.search.pipeline import PoolConnections, SearchRequest  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbeddingCache  # noqa: PLC0415

    settings = load_search_settings()
    settings = replace(settings, rerank=replace(settings.rerank, rerank_enabled=rerank))
    served: dict[str, int] = {}
    calls: dict[str, int] = {}
    tokens = identical = 0
    watermarks: set[int] = set()
    async with AsyncConnectionPool(dsn_api, min_size=2, max_size=2, kwargs={"autocommit": True}, open=False) as pool:
        await pool.wait()
        shared = QueryEmbeddingCache() if share_embedding else None
        pipelines = [pipeline_factory(PoolConnections(pool), settings, shared) for _ in range(2)]
        for q in queries:
            runs = [await p.search(SearchRequest(q, mode=mode)) for p in pipelines]  # type: ignore[arg-type]
            identical += runs[0].ids == runs[1].ids
            for result in runs:
                watermarks.add(result.watermark)
                served[result.served] = served.get(result.served, 0) + 1
                for call in result.calls:
                    calls[str(call.feature)] = calls.get(str(call.feature), 0) + 1
                    tokens += call.tokens
    return Determinism(
        mode, rerank, len(queries), identical, served, calls, tokens, tuple(sorted(watermarks)), share_embedding
    )


def determinism(
    dsn_api: str,
    queries: Sequence[str],
    pipeline_factory: Any,
    *,
    mode: str,
    rerank: bool,
    share_embedding: bool = False,
) -> Determinism:
    return asyncio.run(
        run_twice(dsn_api, queries, pipeline_factory, mode=mode, rerank=rerank, share_embedding=share_embedding)
    )
