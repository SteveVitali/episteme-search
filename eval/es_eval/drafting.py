"""Golden-set drafting and review (spec Part 10 §10.7; REQ-D3-03; M1.8b, M1.8c). M1.9 drafts GS-T, M3.9 GA and GA-N.

- :func:`draw_anchors` draws a set's anchors from S1's LLM-eligible documents, already split (§10.7 "Splits"): each
  scope class's outlets are divided, seeded, into dev outlets and held-out outlets (at least one held out a class), dev
  anchors come from S1's days 1 to 14 of dev outlets and test anchors from days 15 to 21 of held-out outlets, 60% and
  40% of the set, and 20% of the set is then drawn from the test anchors as the reserve. Inside each part, anchors are
  stratified by scope (A2's sample: local 57%, national 36%, state 6%, local at least 30%) and spread over the days
  round-robin, and no topic passes 25% of the set.
- :func:`draft` asks the drafter (Luna, the ``drafting`` role of ``es_eval.judges``) for one draft an anchor, through
  the payload audit, under the set's strict schema; about 1.6 drafts are made a kept item (:func:`drafts_needed`).
- GS-T's anchors get planned query styles (:func:`assign_styles`); one drafting session per style asks for it.
- Review (:data:`REVIEWERS`): GS-T drafts go to Opus in 10 session packets (§10.8) that ``es-eval label`` runs and
  ``es-eval import --reviews`` reads (:func:`review_packets`); GA and GA-N drafts go to Astra (Q-104). A reviewer
  accepts, edits or rejects each draft; :func:`kept_items` turns the accepted and edited drafts into golden items
  (provisional, no labels yet), and :func:`select_items` picks the frozen set to §10.7's composition.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from es_eval.audit import (
    JUDGE_WORDS,
    AuditedPayload,
    AuthoredItem,
    DocumentView,
    Payload,
    Purpose,
    audit,
    drafting_payload,
    relevance_payload,
)
from es_eval.fingerprint import Prompt
from es_eval.golden import FAMILIES, SETS, SIZES, TOPIC_CAP, GoldenFile, composition_problems, split_shares
from es_eval.judges import JudgeSession
from es_eval.reference import REVIEW_SCHEMA_ID, _outside_git

__all__ = [
    "DRAFTS_PER_KEPT",
    "DRAFT_SCHEMAS",
    "REVIEWERS",
    "REVIEW_SCHEMA",
    "SCOPE_SHARES",
    "Anchor",
    "Draft",
    "assign_styles",
    "draft",
    "draft_id",
    "draftable",
    "drafts_needed",
    "draw_anchors",
    "draw_post_anchors",
    "growth_want",
    "kept_items",
    "reserve_short",
    "review_packets",
    "select_growth",
    "select_items",
    "top_up_reserve",
    "top_up_splits",
    "top_up_styles",
]

SCOPE_SHARES: Mapping[str, float] = {"local": 0.57, "national": 0.36, "state": 0.06}  # A2's sample (§10.7)
LOCAL_MIN = 0.30
DRAFTS_PER_KEPT = 1.6
DEV_DAYS = range(1, 15)
TEST_DAYS = range(15, 22)
# Luna drafts all three; Astra (OpenAI, the ``label-astra`` role) reviews GA and GA-N: not Claude, not the drafter
# (Q-104).
REVIEWERS: Mapping[str, str] = {"GS-T": "opus", "GA": "astra", "GA-N": "astra"}
DRAFTER = "judge:gpt-6-luna"
REVIEW_PACKETS = 10  # §10.8 "GS-T draft review": 10 packets


def _strict(properties: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(properties),
        "properties": dict(properties),
    }


_TEXT = {"type": "string"}
_GS_T_TAGS = ["time-sensitive", "rare-identifier", "deep-detail", "local", "broad"]
_GA_TAGS = ["named-person", "numeric", "multi-document", "wire-heavy", "deep-detail"]
DRAFT_SCHEMAS: Mapping[str, dict[str, Any]] = {
    "GS-T": _strict({
        "query": _TEXT, "narrative": _TEXT, "as_of": _TEXT,
        "style": {"type": "string", "enum": [s.split(":", 1)[1] for s in FAMILIES["GS-T"]]},
        "tags": {"type": "array", "items": {"type": "string", "enum": _GS_T_TAGS}},
    }),
    "GA": _strict({"question": _TEXT, "narrative": _TEXT, "as_of": _TEXT,
                   "tags": {"type": "array", "items": {"type": "string", "enum": _GA_TAGS}}}),
    "GA-N": _strict({"question": _TEXT, "narrative": _TEXT, "as_of": _TEXT}),
}  # fmt: skip
# GS-U's drafts are GS-T-shaped queries about a post-snapshot anchor (M1.9 pass 5; ADR-037): the same schema.
DRAFT_SCHEMAS = {**DRAFT_SCHEMAS, "GS-U": DRAFT_SCHEMAS["GS-T"]}
REVIEW_SCHEMA = _strict({
    "reviews": {"type": "array", "items": _strict({
        "draft_id": _TEXT, "verdict": {"type": "string", "enum": ["accept", "edit", "reject"]},
        "text": _TEXT, "narrative": _TEXT,
    })},
})  # fmt: skip


@dataclass(frozen=True)
class Anchor:
    url_key: str
    outlet: str
    scope: str
    day: int  # S1 day, 1 to 21
    topic: str
    eligible: bool = True  # an LLM-eligible document (§10.7: anchors are drawn from these only)


def drafts_needed(set_name: str) -> int:
    """Drafts to make for a set: about 1.6 a kept item (§10.7; about 270 in all)."""
    return math.ceil(SIZES[set_name] * DRAFTS_PER_KEPT)


def _quotas(n: int) -> dict[str, int]:
    total = sum(SCOPE_SHARES.values())
    quotas = {scope: math.floor(n * share / total) for scope, share in SCOPE_SHARES.items()}
    quotas["local"] = max(quotas["local"], math.ceil(n * LOCAL_MIN))
    rest = n - sum(quotas.values())
    for scope in sorted(SCOPE_SHARES, key=SCOPE_SHARES.__getitem__, reverse=True):
        if rest <= 0:
            break
        quotas[scope] += 1
        rest -= 1
    return quotas


def _pick(pool: Sequence[Anchor], n: int, rng: random.Random, topics: Counter[str], cap: int) -> list[Anchor]:
    """``n`` anchors of ``pool``, by scope quota, round-robin over days, under the topic cap; a scope short of
    candidates is filled from the others, local first."""
    by_scope_day: dict[str, dict[int, list[Anchor]]] = defaultdict(lambda: defaultdict(list))
    for anchor in pool:
        by_scope_day[anchor.scope][anchor.day].append(anchor)
    for days in by_scope_day.values():
        for bucket in days.values():
            rng.shuffle(bucket)
    picked: list[Anchor] = []

    def take(scope: str, want: int) -> None:
        days = by_scope_day.get(scope, {})
        while want > 0 and any(days.values()):
            for day in sorted(days):
                bucket = days[day]
                while bucket and topics[bucket[-1].topic] >= cap:
                    bucket.pop()
                if bucket and want > 0:
                    anchor = bucket.pop()
                    topics[anchor.topic] += 1
                    picked.append(anchor)
                    want -= 1

    for scope, quota in _quotas(n).items():
        take(scope, quota)
    for scope in ("local", "national", "state"):
        take(scope, n - len(picked))
    if len(picked) < n:
        raise ValueError(f"only {len(picked)} anchors can be drawn under the rules, {n} wanted")
    return picked


def draw_anchors(
    candidates: Iterable[Anchor], set_name: str, *, seed: int, n: int | None = None
) -> list[tuple[Anchor, str]]:
    """The set's anchors with their splits (dev, test, reserve), drawn by the rules above."""
    size = n or SIZES[set_name]
    rng = random.Random(f"{seed}:{set_name}")  # noqa: S311 -- a seeded draw, not a secret
    eligible = [a for a in candidates if a.eligible]
    held = _held_outlets(eligible, rng)
    dev_pool = [a for a in eligible if a.day in DEV_DAYS and a.outlet not in held]
    test_pool = [a for a in eligible if a.day in TEST_DAYS and a.outlet in held]
    shares = split_shares(size)
    topics: Counter[str] = Counter()
    cap = math.floor(TOPIC_CAP * size)
    dev = _pick(dev_pool, shares["dev"], rng, topics, cap)
    test = _pick(test_pool, shares["test"] + shares["reserve"], rng, topics, cap)
    reserve = set(rng.sample(range(len(test)), shares["reserve"]))
    return [(a, "dev") for a in dev] + [(a, "reserve" if i in reserve else "test") for i, a in enumerate(test)]


def draw_post_anchors(
    candidates: Iterable[Anchor], set_name: str, *, seed: int, n: int, more: Sequence[Mapping[str, int]] = ()
) -> list[tuple[Anchor, str]]:
    """A set's anchors from the days after S1 (GS-U), with their splits: the same outlet holdout, scope quotas, day
    round-robin and topic cap as :func:`draw_anchors`, but no day cut (the set is not tuned on; its split is for
    reporting, §10.7 "Exempt"), so dev and held-out anchors share the post-snapshot days. Each of ``more`` is a later
    round's count by split, drawn after the first ``n`` (and earlier rounds) from the anchors left, by its own seeded
    generator: a later round never changes an earlier one, so drafts already paid for keep their anchors and splits."""
    rng = random.Random(f"{seed}:{set_name}")  # noqa: S311 -- a seeded draw, not a secret
    eligible = [a for a in candidates if a.eligible]
    held = _held_outlets(eligible, rng)
    shares = split_shares(n)
    topics: Counter[str] = Counter()
    cap = math.floor(TOPIC_CAP * n)
    dev = _pick([a for a in eligible if a.outlet not in held], shares["dev"], rng, topics, cap)
    test = _pick([a for a in eligible if a.outlet in held], shares["test"] + shares["reserve"], rng, topics, cap)
    reserve = set(rng.sample(range(len(test)), shares["reserve"]))
    drawn = [(a, "dev") for a in dev] + [(a, "reserve" if i in reserve else "test") for i, a in enumerate(test)]
    for round_, want in enumerate(more, start=1):
        later = random.Random(f"{seed}:{set_name}:more-{round_}")  # noqa: S311 -- a seeded draw, not a secret
        cap = math.floor(TOPIC_CAP * (len(drawn) + sum(want.values())))
        for split in ("dev", "test", "reserve"):
            taken = {a.url_key for a, _s in drawn}
            pool = [a for a in eligible if a.url_key not in taken and (a.outlet in held) == (split != "dev")]
            drawn += [(a, split) for a in _pick(pool, want.get(split, 0), later, topics, cap)]
    return drawn


def _held_outlets(eligible: Sequence[Anchor], rng: random.Random) -> set[str]:
    """Each scope class's outlets divided, seeded: about 40% held out (at least one a class with two or more)."""
    held: set[str] = set()
    for scope in sorted(SCOPE_SHARES):
        outlets = sorted({a.outlet for a in eligible if a.scope == scope})
        rng.shuffle(outlets)
        held |= set(outlets[: max(1, round(len(outlets) * 0.4))] if len(outlets) > 1 else [])
    return held


def reserve_short(splits: Iterable[str]) -> int:
    """How many more reserve items a file of these splits needs to hold 20% (the validator's reserve share)."""
    counts = Counter(splits)
    total, reserve = sum(counts.values()), counts["reserve"]
    return max(0, math.ceil((total - 5 * reserve) / 4))


def top_up_reserve(
    candidates: Iterable[Anchor], set_name: str, *, seed: int, drawn: Sequence[Anchor], want: int, round_: int = 1
) -> list[tuple[Anchor, str]]:
    """``want`` more reserve anchors after a draw whose kept drafts fell under the 20% reserve (drafts that copy their
    anchor are dropped, M1.9): from :func:`draw_anchors`' own test pool (the same held-out outlets, S1's days 15 to
    21), none already drawn, under the topic cap counted over the drawn anchors, by the same scope and day rules,
    seeded by ``seed`` and the round. Deterministic for the same inputs, so a rerun tops up the same anchors."""
    size = SIZES[set_name]
    eligible = [a for a in candidates if a.eligible]
    held = _held_outlets(eligible, random.Random(f"{seed}:{set_name}"))  # noqa: S311 -- draw_anchors' own division
    taken = {a.url_key for a in drawn}
    pool = [a for a in eligible if a.day in TEST_DAYS and a.outlet in held and a.url_key not in taken]
    topics: Counter[str] = Counter(a.topic for a in drawn)
    rng = random.Random(f"{seed}:{set_name}:top-up:{round_}")  # noqa: S311 -- a seeded draw, not a secret
    return [(a, "reserve") for a in _pick(pool, want, rng, topics, math.floor(TOPIC_CAP * size))]


def top_up_splits(
    candidates: Iterable[Anchor],
    set_name: str,
    *,
    seed: int,
    drawn: Sequence[Anchor],
    want: Mapping[str, int],
    admit: Collection[str],
    label: str,
    held_seed: int | None = None,
    size: int | None = None,
) -> list[tuple[Anchor, str]]:
    """More anchors for each split in ``want`` (dev, test, reserve) after a draw, from the anchors in ``admit`` only
    (M1.9: the deep-detail top-up admits anchors whose body runs well past 400 words): dev anchors from
    :func:`draw_anchors`' dev pool, test and reserve anchors from its held-out test pool (the same seeded division of
    outlets), none already drawn, under the topic cap counted over the drawn anchors, by the same scope and day rules,
    seeded by ``seed`` and ``label``. ``held_seed`` is the seed :func:`draw_anchors` ran with (default ``seed``): the
    held-out outlets are that draw's, whatever this top-up's seed. ``size`` is the set's size the topic cap is a share
    of (default §10.7's planned size; a grown GS-T passes its derived n). Deterministic for the same inputs."""
    size = size or SIZES[set_name]
    eligible = [a for a in candidates if a.eligible]
    division = seed if held_seed is None else held_seed
    held = _held_outlets(eligible, random.Random(f"{division}:{set_name}"))  # noqa: S311 -- draw_anchors' own division
    taken = {a.url_key for a in drawn}
    usable = [a for a in eligible if a.url_key not in taken and a.url_key in admit]
    topics: Counter[str] = Counter(a.topic for a in drawn)
    rng = random.Random(f"{seed}:{set_name}:{label}")  # noqa: S311 -- a seeded draw, not a secret
    cap = math.floor(TOPIC_CAP * size)
    out: list[tuple[Anchor, str]] = []
    if want.get("dev"):
        dev_pool = [a for a in usable if a.day in DEV_DAYS and a.outlet not in held]
        out += [(a, "dev") for a in _pick(dev_pool, want["dev"], rng, topics, cap)]
    n_test, n_reserve = want.get("test", 0), want.get("reserve", 0)
    if n_test + n_reserve:
        test_pool = [a for a in usable if a.day in TEST_DAYS and a.outlet in held]
        picked = _pick(test_pool, n_test + n_reserve, rng, topics, cap)
        out += [(a, "test") for a in picked[:n_test]] + [(a, "reserve") for a in picked[n_test:]]
    return out


def drawn_so_far(
    candidates: Iterable[Anchor], set_name: str, planned: Iterable[Anchor], kept: Iterable[Draft], copied: Iterable[str]
) -> list[Anchor]:
    """Every anchor a drafting run has drawn, for :func:`top_up_reserve` to exclude: the planned ones, those whose
    drafts are kept and those whose drafts were dropped for copying (by id). A rerun rebuilds only the main draw, so
    without the last two it would redraw an earlier run's top-up anchors and draft none of them (M1.9 review)."""
    dropped = set(copied)
    taken = {a.url_key: a for a in planned}
    taken.update({d.anchor.url_key: d.anchor for d in kept})
    taken.update({a.url_key: a for a in candidates if a.url_key not in taken and draft_id(set_name, a) in dropped})
    return list(taken.values())


def top_up_styles(
    planned: Sequence[tuple[Anchor, str, str]], extras: Sequence[Anchor]
) -> list[tuple[Anchor, str, str]]:
    """Styles for top-up reserve anchors: each takes the style furthest under its share of the reserve so far
    (§10.7's style counts; ties by name), so the reserve keeps :func:`assign_styles`' proportions as nearly as it
    can."""
    weights = {tag.split(":", 1)[1]: count for tag, count in FAMILIES["GS-T"].items()}
    counts = Counter(style for _a, split, style in planned if split == "reserve")
    out: list[tuple[Anchor, str, str]] = []
    for anchor in extras:
        total = sum(counts.values()) + 1
        style = max(sorted(weights), key=lambda s: total * weights[s] / sum(weights.values()) - counts[s])
        counts[style] += 1
        out.append((anchor, "reserve", style))
    return out


@dataclass(frozen=True)
class Draft:
    draft_id: str
    set_name: str
    anchor: Anchor
    split: str
    output: Mapping[str, Any]  # the drafter's structured output (an authored query or question, its narrative, tags)
    labeler: str  # judge:<model>@<prompt>


def draftable(session: JudgeSession, set_name: str) -> None:
    """Refuse a session that is not the drafter's, or a set without a drafting schema."""
    if session.role.name != "drafting" or set_name not in DRAFT_SCHEMAS:
        raise ValueError(f"{set_name} is drafted by the drafting role under its schema")
    if dict(session.schema) != DRAFT_SCHEMAS[set_name]:
        raise ValueError(f"the session's schema is not {set_name}'s drafting schema")


def draft_id(set_name: str, anchor: Anchor) -> str:
    """A draft's id, stable across batches: the set and a digest of its anchor."""
    return f"{set_name.lower()}-d{hashlib.sha256(anchor.url_key.encode()).hexdigest()[:10]}"


def _largest_remainder(n: int, weights: Mapping[str, int]) -> dict[str, int]:
    total = sum(weights.values())
    exact = {k: n * w / total for k, w in weights.items()}
    quotas = {k: math.floor(v) for k, v in exact.items()}
    for k in sorted(exact, key=lambda k: (quotas[k] - exact[k], k))[: n - sum(quotas.values())]:
        quotas[k] += 1
    return quotas


def assign_styles(drawn: Sequence[tuple[Anchor, str]], *, seed: int) -> list[tuple[Anchor, str, str]]:
    """GS-T's planned query style for each drawn anchor, in each split in the proportions of §10.7's style counts
    (keyword 35, entity 35, question 30, agent 20), seeded. A style's prompt asks the drafter for that style."""
    weights = {tag.split(":", 1)[1]: count for tag, count in FAMILIES["GS-T"].items()}
    rng = random.Random(f"{seed}:styles")  # noqa: S311 -- a seeded plan, not a secret
    planned: list[tuple[Anchor, str, str]] = []
    for split in ("dev", "test", "reserve"):
        part = [anchor for anchor, s in drawn if s == split]
        styles = [style for style, k in _largest_remainder(len(part), weights).items() for _ in range(k)]
        rng.shuffle(styles)
        planned += [(anchor, split, style) for anchor, style in zip(part, styles, strict=True)]
    return planned


def draft(
    session: JudgeSession,
    set_name: str,
    anchors: Sequence[tuple[Anchor, str, DocumentView]],
    *,
    style: str | None = None,
    forbidden: Iterable[str] = (),
    words: int = JUDGE_WORDS,
) -> list[Draft]:
    """One drafting call an anchor (its view read through ``es_eval.audit.read_documents``); a failed call drafts
    nothing for that anchor. With ``style`` (the session's prompt asks for one GS-T style), a draft in another style is
    dropped."""
    draftable(session, set_name)
    banned = tuple(forbidden)
    drafts: list[Draft] = []
    for anchor, split, view in anchors:
        call = session.judge(drafting_payload(session.prompt, [view], forbidden=banned, words=words))
        if call is None or (style is not None and call.output.get("style") != style):
            continue
        labeler = f"{DRAFTER}@{session.prompt.version}"
        drafts.append(Draft(draft_id(set_name, anchor), set_name, anchor, split, call.output, labeler))
    return drafts


def _authored(item: Draft) -> AuthoredItem:
    text = item.output.get("query") or item.output.get("question") or ""
    return AuthoredItem(item.draft_id, f"{text}\nNarrative: {item.output.get('narrative', '')}")


def review_packets(
    drafts: Sequence[Draft],
    views: Mapping[str, DocumentView],
    prompt: Prompt,
    *,
    directory: Path | None = None,
    forbidden: Iterable[str] = (),
    packets: int = REVIEW_PACKETS,
    prefix: str = "review",
    words: int = JUDGE_WORDS,
) -> list[Path] | list[AuditedPayload]:
    """GS-T: one Opus session packet a draft, written to ``directory`` (outside git) for ``es-eval label``. GA, GA-N:
    the audited payloads an Astra session sends. ``views`` maps an anchor's ``url_key`` to its view. ``packets`` and
    ``prefix`` shape a later batch (M1.9's deep-detail top-up: its own prefix, so its packets never collide), and
    ``words`` is the anchor's view length (2,000 for deep-detail drafts, whose fact sits past the first 400 words)."""
    reviewers = {REVIEWERS[d.set_name] for d in drafts}
    if len(reviewers) != 1:
        raise ValueError("a review batch holds one reviewer's drafts")
    banned = tuple(forbidden)
    if reviewers != {"opus"}:  # Astra's session takes Answer-label payloads: authored items and full text only
        return [audit(Payload(Purpose.ANSWER_LABEL, prompt, (_authored(d), views[d.anchor.url_key])), forbidden=banned)
                for d in drafts]  # fmt: skip
    if directory is None:
        raise ValueError("Opus review packets are written to a directory")
    _outside_git(directory).mkdir(parents=True, exist_ok=True)
    size = max(1, math.ceil(len(drafts) / packets))
    paths: list[Path] = []
    for n in range(0, len(drafts), size):
        batch = drafts[n : n + size]
        parts = [relevance_payload(prompt, _authored(d), [views[d.anchor.url_key]], forbidden=banned, words=words).text
                 for d in batch]  # fmt: skip
        ids = [d.draft_id for d in batch]
        item = {**REVIEW_SCHEMA["properties"]["reviews"]["items"]}
        item["properties"] = {**item["properties"], "draft_id": {"type": "string", "enum": ids}}
        schema = _strict({"reviews": {"type": "array", "minItems": len(ids), "maxItems": len(ids), "items": item}})
        packet_id = f"{prefix}-{n // size + 1:03d}"
        packet = {
            "schema": REVIEW_SCHEMA_ID, "packet_id": packet_id, "drafts": ids,
            "prompt_version": prompt.version, "prompt_sha256": prompt.sha256, "instructions": prompt.text,
            "input": "\n\n".join(parts), "json_schema": schema,
        }  # fmt: skip
        path = directory / f"{packet_id}.json"
        path.write_text(json.dumps(packet, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        paths.append(path)
    return paths


def kept_items(
    drafts: Sequence[Draft], reviews: Mapping[str, Mapping[str, Any]], first_day: date, labelled_at: str
) -> list[dict[str, Any]]:
    """Golden items of the accepted and edited drafts (an edit's text and narrative replace the draft's); rejected and
    unreviewed drafts are dropped. Items are provisional and carry no labels until judged."""
    items: list[dict[str, Any]] = []
    for d in drafts:
        review = reviews.get(d.draft_id)
        if review is None or review["verdict"] == "reject":
            continue
        edited = review["verdict"] == "edit"
        text = review["text"] if edited else d.output.get("query") or d.output.get("question")
        narrative = review["narrative"] if edited else d.output.get("narrative")
        tags = [*d.output.get("tags", ()), d.anchor.topic]
        if "style" in d.output:
            tags.append(f"style:{d.output['style']}")
        items.append({
            "item_id": d.draft_id.replace("-d", "-"), "set": d.set_name, "text": text, "narrative": narrative,
            "as_of": d.output.get("as_of"), "anchors": [d.anchor.url_key], "anchor_outlet": d.anchor.outlet,
            "anchor_scope": d.anchor.scope, "anchor_date": (first_day + timedelta(days=d.anchor.day - 1)).isoformat(),
            "tags": sorted(set(tags)), "split": d.split, "labeler": d.labeler, "provisional": True, "labels": {},
            "labelled_at": labelled_at,
        })  # fmt: skip
    return items


def _scarcity(pool: Sequence[Mapping[str, Any]], minimums: Mapping[str, int]) -> dict[str, float]:
    """Each tag minimum's weight: the minimum over the kept items that carry the tag (a scarce tag weighs most)."""
    supply = Counter(tag for item in pool for tag in item["tags"])
    return {tag: minimum / max(supply[tag], 1) for tag, minimum in minimums.items()}


def select_items(kept: Sequence[Mapping[str, Any]], set_name: str, *, seed: int) -> list[dict[str, Any]]:
    """The frozen set from the kept items: §10.7's size and 60/20/20 shares, the family counts (GS-T's styles) met
    first, seeded; inside each, items carrying the scarcest minimum tags (§10.7 "Tag minimums": a tag whose minimum is
    a large share of the kept items carrying it) are taken first, the rest in seeded order (M1.9: 4 of 178 GS-T drafts
    were deep-detail, and a tag-blind choice dropped them all). ``ValueError`` naming what is short (draft more for it)
    when the kept items cannot meet §10.7's composition or its tag minimums."""
    rng = random.Random(f"{seed}:{set_name}:select")  # noqa: S311 -- a seeded choice, not a secret
    family = FAMILIES.get(set_name, {})
    quotas = split_shares(SIZES[set_name])
    minimums = SETS[set_name].minimums
    pool = [dict(item) for item in kept]
    rng.shuffle(pool)
    weight = _scarcity(pool, minimums)
    pool.sort(key=lambda item: -sum(weight.get(tag, 0.0) for tag in item["tags"]))  # stable: ties keep the shuffle
    chosen: list[dict[str, Any]] = []
    for split, want in quotas.items():
        part = [item for item in pool if item["split"] == split]
        styles = _largest_remainder(want, family) if family else {}
        for tag, k in styles.items():
            matching = [item for item in part if tag in item["tags"]][:k]
            chosen += matching
            part = [item for item in part if item not in matching]
        chosen += part[: want - sum(1 for item in chosen if item["split"] == split)]
    problems = composition_problems(GoldenFile({}, chosen), set_name)
    held = Counter(tag for item in chosen for tag in item["tags"])
    problems += [f"{tag}: {held[tag]} items, at least {minimum}" for tag, minimum in minimums.items()
                 if held[tag] < minimum]  # fmt: skip
    if problems:
        raise ValueError(f"the kept {set_name} items cannot make the frozen set: {'; '.join(problems)}")
    return sorted(chosen, key=lambda item: str(item["item_id"]))


# ---- GS-T's growth to the derived n (§10.7 "Power"; M1.9 pass 6, ADR-038) -----------------------------------------


def growth_want(
    frozen_splits: Iterable[str], n: int, per_kept: float = DRAFTS_PER_KEPT
) -> tuple[dict[str, int], dict[str, int]]:
    """What a grown set of ``n`` items needs beyond the frozen one: the kept items each split must add to reach the
    60/20/20 shares of ``n`` (§10.7 "Shares"), and the drafts to draw for them, ``per_kept`` a kept item (§10.7: about
    1.6). ``ValueError`` when the frozen set already holds more of a split than ``n``'s share (a set never shrinks)."""
    held = Counter(frozen_splits)
    shares = split_shares(n)
    over = [split for split, want in shares.items() if held[split] > want]
    if over:
        raise ValueError(f"the frozen set already holds more {', '.join(over)} items than {n}'s 60/20/20 shares")
    kept = {split: shares[split] - held[split] for split in shares}
    return kept, {split: math.ceil(k * per_kept) for split, k in kept.items()}


def select_growth(
    kept: Sequence[Mapping[str, Any]], frozen: Sequence[Mapping[str, Any]], set_name: str, n: int, *, seed: int
) -> list[dict[str, Any]]:
    """The items a grown set adds to its frozen items, from the reviewed growth drafts kept: each split filled to the
    60/20/20 shares of ``n``; inside a split, each style (GS-T's family) toward its share of the grown split first
    (§10.7's style counts scaled to ``n``; a style the frozen items already over-fill takes none), the rest in seeded
    order. The frozen items are never changed or dropped. ``ValueError`` naming what is short (draft more for it)
    when the grown set cannot meet §10.7's composition, its tag minimums or the topic cap."""
    rng = random.Random(f"{seed}:{set_name}:grow")  # noqa: S311 -- a seeded choice, not a secret
    family = FAMILIES.get(set_name, {})
    frozen_ids = {str(item["item_id"]) for item in frozen}
    pool = [dict(item) for item in kept if str(item["item_id"]) not in frozen_ids]
    rng.shuffle(pool)
    want, _drafts = growth_want((str(item["split"]) for item in frozen), n)
    shares = split_shares(n)
    chosen: list[dict[str, Any]] = []
    for split, k in want.items():
        part = [item for item in pool if item["split"] == split]
        have = Counter(tag for item in frozen if item["split"] == split for tag in item["tags"] if tag in family)
        styles = _largest_remainder(shares[split], family) if family else {}
        taken: list[dict[str, Any]] = []
        for tag, target in sorted(styles.items(), key=lambda st: (have[st[0]] - st[1], st[0])):  # most short first
            matching = [item for item in part if tag in item["tags"]][: max(0, min(target - have[tag], k - len(taken)))]
            taken += matching
            part = [item for item in part if item not in matching]
        taken += part[: k - len(taken)]
        if len(taken) < k:
            raise ValueError(f"the kept {set_name} growth drafts hold {len(taken)} {split} items, {k} wanted")
        chosen += taken
    grown = [*(dict(item) for item in frozen), *chosen]
    problems = composition_problems(GoldenFile({}, grown), set_name)
    held = Counter(tag for item in grown for tag in item["tags"])
    problems += [f"{tag}: {held[tag]} items, at least {minimum}" for tag, minimum in SETS[set_name].minimums.items()
                 if held[tag] < minimum]  # fmt: skip
    if problems:
        raise ValueError(f"the grown {set_name} cannot be made from the kept drafts: {'; '.join(problems)}")
    return sorted(chosen, key=lambda item: str(item["item_id"]))
