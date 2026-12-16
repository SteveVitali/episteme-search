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
from dataclasses import dataclass, field, replace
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
    "RepinError",
    "anchor_candidates",
    "anchor_sizes",
    "copies_anchor",
    "draft_gs_t",
    "draft_items",
    "drafts_from_items",
    "draw_record",
    "draw_watermark",
    "drawn_gs_t",
    "freeze_gs_t",
    "golden_header",
    "gs_k_items",
    "gs_m_seeds",
    "long_anchors",
    "manifest_digest",
    "plan_deep_top_up",
    "plan_gs_t",
    "repin_drafts",
    "run_twice",
    "s1_day",
    "syndication_groups",
    "topic_of",
    "write_golden",
]

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
GS_T_STYLES = ("keyword", "entity", "question", "agent")
DRAFT_PROMPTS = {style: f"draft-gs-t-{style}-1" for style in GS_T_STYLES}
REVIEW_PROMPT = "review-gs-t-1"
# The deep-detail top-up (M1.9 pass 2, ADR-034): one drafting prompt a style that asks for a fact past the first 400
# words, and a review prompt that rejects a draft whose fact is not past them.
DEEP_TAG = "deep-detail"
DEEP_PROMPTS = {style: f"draft-gs-t-{style}-deep-1" for style in GS_T_STYLES}
REVIEW_DEEP_PROMPT = "review-gs-t-deep-1"
DEEP_MIN_WORDS = 700  # an anchor's body runs this far, so a fact can sit well past its first 400 words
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


def plan_gs_t(
    conn: Conn, first_day: date, watermark: int, seed: int
) -> tuple[list[Anchor], dict[str, UUID], list[tuple[Anchor, str, str]]]:
    """GS-T's main draw at ``watermark``: the candidates, their ids, and the planned (anchor, split, style) list
    (``drafting.draw_anchors`` then ``assign_styles``, both seeded)."""
    candidates, ids = anchor_candidates(conn, first_day, watermark)
    drawn = drafting.draw_anchors(candidates, "GS-T", seed=seed, n=drafting.drafts_needed("GS-T"))
    return candidates, ids, drafting.assign_styles(drawn, seed=seed)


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
    untagged: list[str] = field(default_factory=list)  # drafts without the tag the run requires (dropped, paid)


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
        run.untagged = list(earlier.get("untagged", []))
    return run


def _save(
    run: DraftingRun, out: Path, report: Path, header: Mapping[str, Any], first_day: date, *, extra: Mapping[str, Any]
) -> None:
    items = draft_items(list(run.drafts.values()), first_day, run.stamps)
    write_golden(out, {**header, **({"banner": golden.BANNER} if items else {})}, items)
    report.parent.mkdir(parents=True, exist_ok=True)
    body = {**extra, "banner": golden.BANNER, "drafts": len(run.drafts), "copied": sorted(run.copied),
            "sessions": run.sessions}  # fmt: skip
    if run.untagged:
        body["untagged"] = sorted(run.untagged)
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
    require_tag: str | None = None,
) -> DraftingRun:
    """GS-T's drafts, one style session at a time (``open_style_session(style, n)``), one call an anchor. The draft
    file and the report are written after every call, so a failure or an interrupt loses no paid draft, and a rerun
    drafts only the anchors without a kept, copied or untagged draft. ``header`` is the file's header without its
    banner. With ``require_tag`` (the deep-detail top-up) a draft the drafter did not tag with it is dropped."""
    run = _read_previous(out, report, header, first_day)
    done = set(run.drafts) | set(run.copied) | set(run.untagged)
    for style in GS_T_STYLES:
        todo = [(a, split) for a, split, st in planned
                if st == style and drafting.draft_id("GS-T", a) not in done]  # fmt: skip
        if not todo:
            continue
        session = open_style_session(style, len(todo))
        try:
            for anchor, split in todo:
                view = views[anchor.url_key]
                for d in drafting.draft(session, "GS-T", [(anchor, split, view)], style=style, words=words):
                    if copies_anchor(d.output, view):
                        run.copied.append(d.draft_id)
                    elif require_tag is not None and require_tag not in d.output.get("tags", ()):
                        run.untagged.append(d.draft_id)
                    else:
                        run.drafts[d.draft_id], run.stamps[d.draft_id] = d, now()
                _save(run, out, report, header, first_day, extra=extra)
        finally:
            run.sessions.append({**session.report(), "style": style, "anchors": len(todo)})
            _save(run, out, report, header, first_day, extra=extra)
    return run


# ---- the deep-detail top-up (M1.9 pass 2; ADR-034) ----------------------------------------------------------------

_LONG = """
SELECT d.url_key FROM llm_eligible_documents d
 WHERE d.ingest_seq <= %(watermark)s
   AND array_length(regexp_split_to_array(btrim(d.body), '\\s+'), 1) >= %(words)s
"""


def long_anchors(conn: Conn, watermark: int, words: int = DEEP_MIN_WORDS) -> set[str]:
    """The ``url_key`` of S1's LLM-eligible documents whose body holds at least ``words`` words at ``watermark``."""
    return {str(row[0]) for row in conn.execute(_LONG, {"watermark": watermark, "words": words})}


_SIZES = """
SELECT d.url_key, d.word_count, d.syndication_group_id::text
  FROM llm_eligible_documents d WHERE d.ingest_seq <= %(watermark)s
 ORDER BY d.url_key
"""


def anchor_sizes(conn: Conn, watermark: int) -> list[tuple[str, int, str | None]]:
    """Each LLM-eligible document's ``url_key``, word count and syndication group at ``watermark`` (M3.9's draws)."""
    return [(str(key), int(words), group) for key, words, group in conn.execute(_SIZES, {"watermark": watermark})]


def plan_deep_top_up(
    candidates: Sequence[Anchor],
    drawn: Sequence[Anchor],
    long_keys: Iterable[str],
    want: Mapping[str, int],
    *,
    seed: int,
    report: Path,
    held_seed: int | None = None,
    label: str = DEEP_TAG,
    size: int | None = None,
) -> list[tuple[Anchor, str, str]]:
    """A top-up's planned (anchor, split, style) — the deep-detail top-up's (``label`` ``deep-detail``, ADR-034) or
    the growth's (``label`` ``grow``, every anchor admitted, ``size`` the grown n for the topic cap; ADR-038): read
    back from ``report`` when it holds a plan (a rerun drafts the same anchors), else drawn by
    ``drafting.top_up_splits`` from the admitted anchors not yet drawn, styled by ``drafting.assign_styles``; the
    held-out outlets are those of the main draw's ``held_seed``. A planned anchor missing from ``candidates`` is
    refused (stop and ask)."""
    by_key = {a.url_key: a for a in candidates}
    if report.exists():
        recorded = json.loads(report.read_text(encoding="utf-8")).get("planned")
        if recorded:
            missing = [key for key, _split, _style in recorded if key not in by_key]
            if missing:
                raise ValueError(f"{len(missing)} planned top-up anchor(s) are no candidates now: {missing[:3]}")
            return [(by_key[key], split, style) for key, split, style in recorded]
    extras = drafting.top_up_splits(candidates, "GS-T", seed=seed, drawn=drawn, want=want, admit=set(long_keys),
                                    label=label, held_seed=held_seed, size=size)  # fmt: skip
    return drafting.assign_styles(extras, seed=seed)


def drawn_gs_t(
    candidates: Sequence[Anchor],
    planned_main: Sequence[Anchor],
    drafted: Iterable[str],
    reports: Iterable[Mapping[str, Any]],
) -> list[Anchor]:
    """Every GS-T anchor drawn so far, for a later top-up to exclude: the main draw's planned anchors, every candidate
    with a draft in the drafts file (by id), and those each drafting report planned, dropped for copying or for a
    missing tag (M1.9 pass 6: the growth draws past the main draw, its reserve top-ups and the deep-detail top-up)."""
    known = set(drafted)
    planned_keys: set[str] = set()
    for report in reports:
        known |= set(report.get("copied", ())) | set(report.get("untagged", ()))
        planned_keys |= {str(row[0]) for row in report.get("planned", ())}
    taken = {a.url_key: a for a in planned_main}
    for a in candidates:
        if a.url_key not in taken and (drafting.draft_id("GS-T", a) in known or a.url_key in planned_keys):
            taken[a.url_key] = a
    return list(taken.values())


# ---- GS-T's freeze (M1.9 pass 2; ADR-034) -------------------------------------------------------------------------


@dataclass
class Freeze:
    """The frozen GS-T items and what the freeze did: the verdicts, the kept items dropped for copying their anchor
    after an edit, and the chosen ids."""

    items: list[dict[str, Any]]
    verdicts: dict[str, str]
    copied: list[str]
    kept: int


def freeze_gs_t(
    drafts: Sequence[Draft],
    reviews: Mapping[str, Mapping[str, Any]],
    first_day: date,
    *,
    seed: int,
    labelled_at: str,
    copies: Any,
    grades: Mapping[str, Mapping[str, int]] | None = None,
    labeler: str | None = None,
) -> Freeze:
    """GS-T's frozen items: every draft reviewed (refused otherwise), the accepted and edited ones kept
    (``drafting.kept_items``), an edited item whose text or narrative now copies its anchor dropped (``copies(item)``,
    §10.6), then §10.7's selection (``drafting.select_items``: shares, styles, tag minimums). With ``grades`` (query id
    -> url_key -> grade, copies already given their member's grade) each item carries ``labels.grades`` under
    ``labeler`` (Luna's, provisional until calibration passes)."""
    unreviewed = sorted(d.draft_id for d in drafts if d.draft_id not in reviews)
    if unreviewed:
        raise ValueError(f"{len(unreviewed)} draft(s) have no review; label their packets first: {unreviewed[:3]}")
    kept = drafting.kept_items(drafts, reviews, first_day, labelled_at)
    copied = sorted(str(item["item_id"]) for item in kept if copies(item))
    chosen = drafting.select_items([item for item in kept if item["item_id"] not in copied], "GS-T", seed=seed)
    if grades is not None:
        missing = sorted(str(item["item_id"]) for item in chosen if not grades.get(str(item["item_id"])))
        if missing:
            raise ValueError(f"{len(missing)} chosen item(s) have no grades; judge their pools first: {missing[:3]}")
        for item in chosen:
            item["labels"] = {"grades": dict(sorted(grades[str(item["item_id"])].items()))}
            item["labeler"] = labeler or item["labeler"]
    verdicts = {d.draft_id: str(reviews[d.draft_id]["verdict"]) for d in drafts}
    return Freeze(chosen, verdicts, copied, len(kept))


# ---- GS-K: known items by construction (§10.7; Q-105, ADR-032; M1.9 pass 2) ---------------------------------------

_GROUPS = """
SELECT d.url_key, m.url_key
  FROM listable_documents d
  JOIN listable_documents m ON m.syndication_group_id = d.syndication_group_id AND m.ingest_seq <= %(watermark)s
 WHERE d.url_key = ANY (%(keys)s) AND d.syndication_group_id IS NOT NULL
"""


def syndication_groups(conn: Conn, url_keys: Sequence[str], watermark: int) -> dict[str, list[str]]:
    """Each anchor's known items: the anchor and every listable member of its syndication group at ``watermark``,
    sorted (an anchor in no group is its own only member)."""
    groups: dict[str, set[str]] = {key: {key} for key in url_keys}
    for anchor, member in conn.execute(_GROUPS, {"keys": list(url_keys), "watermark": watermark}):
        groups[str(anchor)].add(str(member))
    return {key: sorted(members) for key, members in groups.items()}


def gs_k_items(
    drawn: Sequence[tuple[Anchor, str]],
    groups: Mapping[str, Sequence[str]],
    first_day: date,
    *,
    seed: int,
    labelled_at: str,
) -> list[dict[str, Any]]:
    """GS-K's items from its drawn anchors (``drafting.draw_anchors``, split for reporting only): half query by the
    anchor's headline and half by its 3 rarest keywords (§10.7), assigned seeded; git keeps the anchor and its mode,
    never the query, which is computed at run time from the materialized anchor (§10.6). The label is the anchor and its
    syndication group, made by construction (labeler exactly ``construction:anchor-syndication-group``, Q-105): no
    model, no operator, not provisional."""
    modes = [golden.KNOWN_ITEM_MODES[n % 2] for n in range(len(drawn))]
    random.Random(f"{seed}:GS-K:modes").shuffle(modes)  # noqa: S311 -- a seeded assignment, not a secret
    items = []
    for (anchor, split), mode in zip(drawn, modes, strict=True):
        anchor_date = first_day + timedelta(days=anchor.day - 1)
        items.append({
            "item_id": f"gs-k-{hashlib.sha256(anchor.url_key.encode()).hexdigest()[:10]}", "set": "GS-K",
            "as_of": anchor_date.isoformat(), "anchors": [anchor.url_key], "anchor_outlet": anchor.outlet,
            "anchor_scope": anchor.scope, "anchor_date": anchor_date.isoformat(),
            "tags": sorted({anchor.topic, f"mode:{mode}"}), "split": split, "labeler": golden.GS_K_LABELER,
            "provisional": False, "labels": {"mode": mode, "group": list(groups[anchor.url_key])},
            "labelled_at": labelled_at,
        })  # fmt: skip
    return sorted(items, key=lambda item: str(item["item_id"]))


def gs_m_seeds(drawn: Sequence[tuple[Anchor, str]], first_day: date) -> list[dict[str, Any]]:
    """GS-M's 30 seeds (§10.7 "GS-M similar": stratified documents; ADR-035): the drawn anchors
    (``drafting.draw_anchors``, split for reporting only) as text-free records, ordered by ``url_key``. They carry no
    label: the labels are the judged top 10 of the similar-documents endpoint (EP-04), which M2.1 builds, so no GS-M
    golden file exists before then (D-M1.9-3)."""
    seeds = []
    for anchor, split in drawn:
        anchor_date = first_day + timedelta(days=anchor.day - 1)
        seeds.append({"url_key": anchor.url_key, "outlet": anchor.outlet, "scope": anchor.scope,
                      "date": anchor_date.isoformat(), "topic": anchor.topic, "split": split})  # fmt: skip
    return sorted(seeds, key=lambda seed: str(seed["url_key"]))


# ---- the re-pin and the draw watermark (M1.9a; ADR-031) ----------------------------------------------------------


class RepinError(ValueError):
    """A draft's anchor is not in the rewritten manifest, not listable, or past the draw's watermark: stop and ask
    (drafts are never redrawn or dropped)."""


def draw_watermark(report: Path, manifest_watermark: int) -> int:
    """The watermark GS-T's anchors are drawn at: the one the drafting report recorded when drafts exist, else the
    manifest's. A repaired S1 moves the manifest's watermark; the draw keeps its own, so a rerun plans the same anchors
    and pays for none (M1.9a)."""
    if report.exists():
        recorded = json.loads(report.read_text(encoding="utf-8")).get("watermark")
        if isinstance(recorded, int):
            return recorded
    return manifest_watermark


def draw_record(report: Path, out: Path, planned_ids: Iterable[str]) -> dict[str, int]:
    """The draw's counts for the drafting report: ``drawn`` counts every anchor drawn so far (this plan's, and every
    draft kept in ``out`` or copied in ``report``, which holds earlier top-up anchors), and ``top_up_rounds`` keeps an
    earlier run's rounds; so a rerun that draws nothing new leaves the record as it was (M1.9a)."""
    drawn = set(planned_ids)
    rounds = 0
    if out.exists():
        drawn |= {str(item["item_id"]) for item in golden.read_golden_file(out).items}
    if report.exists():
        earlier = json.loads(report.read_text(encoding="utf-8"))
        drawn |= set(earlier.get("copied", []))
        rounds = int(earlier.get("top_up_rounds", 0))
    return {"drawn": len(drawn), "top_up_rounds": rounds}


_LISTABLE_AT = "SELECT url_key, ingest_seq FROM listable_documents WHERE url_key = ANY (%s)"


def repin_drafts(
    conn: Conn, drafts: Path, report: Path, manifest: Path, manifest_rows: Iterable[str]
) -> dict[str, Any]:
    """Re-pin the GS-T drafts to a rewritten manifest without redrawing them (M1.9a): every draft's anchor must be a
    row of the manifest (``manifest_rows``, its ``url_key`` set), listable in the evaluation database, at or below the
    draw's watermark (the report's ``watermark``). Only the drafts header's ``manifest_sha256`` and the report's pin
    fields change: ``manifest_sha256`` takes the new digest and ``previous_manifest_sha256`` lists the earlier ones.
    Every item line stays byte-identical. Returns what changed."""
    text = drafts.read_text(encoding="utf-8")
    first, sep, rest = text.partition("\n")
    header = json.loads(first)
    items = golden.read_golden_file(drafts).items
    body = json.loads(report.read_text(encoding="utf-8"))
    watermark = int(body["watermark"])
    anchors = sorted({item["anchors"][0] for item in items})
    listed = set(manifest_rows)
    found = {key: int(seq) for key, seq in conn.execute(_LISTABLE_AT, [anchors]).fetchall()}
    problems = [f"{key}: not in the rewritten manifest" for key in anchors if key not in listed]
    problems += [f"{key}: not listable" for key in anchors if key not in found]
    problems += [f"{key}: ingest_seq {seq} is past the draw's watermark {watermark}"
                 for key, seq in sorted(found.items()) if seq > watermark]  # fmt: skip
    if problems:
        raise RepinError(f"{len(problems)} anchor(s) cannot be re-pinned; stop and ask: " + "; ".join(problems[:5]))
    digest = manifest_digest(manifest)
    previous = header["manifest_sha256"]
    if previous == digest:
        return {"manifest_sha256": digest, "previous_manifest_sha256": body.get("previous_manifest_sha256", []),
                "anchors": len(anchors), "changed": False}  # fmt: skip
    header["manifest_sha256"] = digest
    drafts.write_text(json.dumps(header, sort_keys=True, ensure_ascii=False) + sep + rest, encoding="utf-8")
    earlier = [*body.get("previous_manifest_sha256", []), previous]
    body.update({"manifest_sha256": digest, "previous_manifest_sha256": earlier})
    report.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {"manifest_sha256": digest, "previous_manifest_sha256": earlier, "anchors": len(anchors), "changed": True}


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
    from es.search.budget import SpendLedger  # noqa: PLC0415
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
        ledger = SpendLedger()  # §5.1.3 step 11: every Voyage call a spend_calls row of the evaluation database (M1.9a)
        for q in queries:
            runs = [await p.search(SearchRequest(q, mode=mode)) for p in pipelines]  # type: ignore[arg-type]
            identical += runs[0].ids == runs[1].ids
            for result in runs:
                watermarks.add(result.watermark)
                served[result.served] = served.get(result.served, 0) + 1
                await ledger.record(pool.connection, list(result.calls))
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
