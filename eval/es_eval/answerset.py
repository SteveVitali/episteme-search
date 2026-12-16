"""The answer side's golden sets: GA, GA-U, GA-N, GA-X and GSum (spec Part 10 §10.7; REQ-D3-03; M3.9, ADR-056).

- :func:`plan_drafts` draws the anchors of one round: GA's in three kinds (a story with its nearest stories at other
  outlets, a widely syndicated item, a long document for a deep detail), GA-N's and GA-U's. Every set has one division
  of outlets into dev and held-out ones, and its dev and held-out days. GA-U's ``absent`` anchors come from the
  post-snapshot database's days, which S1 cannot answer (§10.7; ADR-037).
- :func:`review_groups` puts the GA and GA-N drafts into the few requests that Astra reviews, each draft with the
  documents its drafter saw. :func:`golden_item` applies the verdict.
- :func:`confirmed` is GA-U's rule: Sol and Astra read what retrieval finds on S1, and both must say that it does not
  answer the question, and for a near miss that the story is there.
- :func:`choose` takes the frozen set from what was kept: seeded draws, the first that the validator passes.
- :func:`ga_x` gives the six authored items (``es_eval.adversarial``), :func:`gsum_items` draws GSum.

Nothing here calls a vendor. Plans, drafts and reviews stay outside git until ``choose`` has passed them."""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Final

from es_eval import adversarial, drafting, golden, searcheval
from es_eval.audit import AuditedPayload, AuthoredItem, DocumentView, Part, Payload, Purpose, audit
from es_eval.drafting import DEV_DAYS, REVIEW_SCHEMA, TEST_DAYS, Anchor
from es_eval.fingerprint import Prompt
from es_eval.golden import GoldenFile

__all__ = [
    "CONFIRM_SCHEMA", "KINDS", "Kind", "Planned", "choose", "confirm_payload", "confirmed", "copies",
    "fields", "ga_x", "golden_item", "gsum_items", "plan_drafts", "read_plan", "review_groups", "review_payload",
    "write_plan",
]  # fmt: skip

DEEP_WORDS: Final = 2_000
SHORT_WORDS: Final = 600  # a near miss's anchor is shown whole to whoever reads 600 words of it
GA_N_TOPICS: Final = frozenset(
    f"topic:{t}" for t in ("politics", "elections", "election", "government", "opinion", "immigration", "education",
                           "environment", "healthcare", "courts", "legislature", "guns", "climate")
)  # fmt: skip
CONFIRM_SCHEMA: Final[Mapping[str, Any]] = {
    "type": "object", "additionalProperties": False, "required": ["answered", "story_present"],
    "properties": {"answered": {"type": "boolean"}, "story_present": {"type": "boolean"}},
}  # fmt: skip


@dataclass(frozen=True)
class Kind:
    """How one kind of draft is made. ``want`` are the first round's anchors by split."""

    set_name: str
    prompt: str
    want: Mapping[str, int]
    words: int = SHORT_WORDS
    tag: str | None = None
    related: int = 0  # how many other outlets' documents on the story are shown with the anchor


KINDS: Final[Mapping[str, Kind]] = {
    "deep": Kind("GA", "draft-ga-deep-1", {"dev": 10, "test": 3, "reserve": 3}, DEEP_WORDS, "deep-detail"),
    "wire": Kind("GA", "draft-ga-1", {"dev": 10, "test": 3, "reserve": 3}, tag="wire-heavy"),
    "story": Kind("GA", "draft-ga-1", {"dev": 28, "test": 10, "reserve": 10}, related=2),
    "normative": Kind("GA-N", "draft-ga-n-1", {"dev": 3, "test": 2, "reserve": 2}),
    "absent": Kind("GA-U", "draft-ga-u-absent-1", {"dev": 5, "test": 2, "reserve": 3}, tag="kind:absent"),
    "near": Kind("GA-U", "draft-ga-u-near-1", {"dev": 5, "test": 2, "reserve": 3}, tag="kind:near-miss"),
}
_REVIEWED_AS: Final = {"deep": "answerable, deep detail", "wire": "answerable", "story": "answerable",
                       "normative": "normative"}  # fmt: skip
PER_OUTLET: Final = 3
SPARE: Final = 2  # story anchors drawn for each one wanted: some have no other outlet's story beside them
LEAST_SPARE: Final = 15  # in a small round


# ---- the plan -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Planned:
    """One draft to make: its anchor, its split and the documents its drafter sees, the anchor's first."""

    draft_id: str
    kind: str
    split: str
    anchor: Anchor
    shown: tuple[str, ...]

    @property
    def set_name(self) -> str:
        return KINDS[self.kind].set_name


WIRE_COPIES: Final = 4  # "wire-heavy": at least this many eligible copies of one item in S1


def fields(rows: Iterable[tuple[str, int, str | None]]) -> tuple[dict[str, int], set[str]]:
    """From ``searcheval.anchor_sizes``: each document's word count, and one member of each widely syndicated item."""
    words: dict[str, int] = {}
    groups: defaultdict[str, list[str]] = defaultdict(list)
    for key, count, group in rows:
        words[key] = count
        if group is not None:
            groups[group].append(key)
    rng = random.Random("wire")  # noqa: S311 -- a seeded draw, not a secret
    return words, {rng.choice(sorted(keys)) for _, keys in sorted(groups.items()) if len(keys) >= WIRE_COPIES}


def _draw(
    pool: Sequence[Anchor], want: Mapping[str, int], held: Collection[str], rng: random.Random, *,
    topics: Counter[str], cap: int, post: bool = False,
) -> list[tuple[Anchor, str]]:  # fmt: skip
    """Anchors for each split of ``want``: dev from dev outlets and days, the others from held-out ones. Post-snapshot
    anchors have no chronological cut."""
    out: list[tuple[Anchor, str]] = []
    if want.get("dev"):
        dev = _thinned([a for a in pool if a.outlet not in held and (post or a.day in DEV_DAYS)], rng)
        out += [(a, "dev") for a in drafting._pick(dev, want["dev"], rng, topics, cap)]
    splits = [split for split in ("test", "reserve") for _ in range(want.get(split, 0))]
    if splits:
        others = _thinned([a for a in pool if a.outlet in held and (post or a.day in TEST_DAYS)], rng)
        picked = drafting._pick(others, len(splits), rng, topics, cap)
        rng.shuffle(picked)  # they come by scope, local first, so a split would take one scope
        out += list(zip(picked, splits, strict=True))
    rng.shuffle(out)  # and so would a caller that keeps the first of them
    return out


def _thinned(pool: Sequence[Anchor], rng: random.Random) -> list[Anchor]:
    """At most ``PER_OUTLET`` anchors of each outlet: a few outlets publish a large part of S1."""
    of: defaultdict[str, list[Anchor]] = defaultdict(list)
    for anchor in rng.sample(pool, len(pool)):
        if len(of[anchor.outlet]) < PER_OUTLET:
            of[anchor.outlet].append(anchor)
    return [anchor for outlet in sorted(of) for anchor in of[outlet]]


def _cap(set_name: str, n: int) -> int:
    """GA's frozen set may hold 12 of a topic, so no more are drawn. The small sets are drawn at twice their share."""
    share = golden.TOPIC_CAP * golden.SIZES[set_name]
    return int(share) if set_name == "GA" else max(2, int(2 * share), n // 4)


def plan_drafts(
    s1: Sequence[Anchor], post: Sequence[Anchor], words: Mapping[str, int], wire: Collection[str], *, seed: int,
    related: Callable[[Anchor, int], tuple[str, ...]], earlier: Sequence[Planned] = (),
    want: Mapping[str, Mapping[str, int]] | None = None,
) -> list[Planned]:  # fmt: skip
    """The drafts of one round. ``earlier`` rounds keep their anchors, and a later one draws others by its own seed.
    ``related`` names the nearest stories of other outlets; a story anchor without any is passed over."""
    round_ = "" if not earlier else f":{len(earlier)}"
    planned: list[Planned] = []
    for set_name in ("GA", "GA-N", "GA-U"):
        both = [*s1, *(post if set_name == "GA-U" else ())]
        held = drafting._held_outlets(both, random.Random(f"{seed}:{set_name}"))  # noqa: S311 -- a seeded division
        rng = random.Random(f"{seed}:{set_name}{round_}")  # noqa: S311 -- a seeded draw, not a secret
        mine = [p for p in earlier if p.set_name == set_name]
        taken, topics = {p.anchor.url_key for p in mine}, Counter(p.anchor.topic for p in mine)
        pools: dict[str, list[Anchor]] = {
            "deep": [a for a in s1 if words.get(a.url_key, 0) >= searcheval.DEEP_MIN_WORDS],
            "wire": [a for a in s1 if a.url_key in wire],
            "story": list(s1),
            "normative": [a for a in s1 if a.topic in GA_N_TOPICS and a.scope != "state"],
            "absent": list(post),
            "near": [a for a in s1 if words.get(a.url_key, SHORT_WORDS) < SHORT_WORDS],
        }
        for name, kind in KINDS.items():
            wanted = (want or {}).get(name, {}) if want is not None else kind.want
            if kind.set_name != set_name or not any(wanted.values()):
                continue
            ask = {s: max(n * SPARE, n + LEAST_SPARE) if kind.related else n for s, n in wanted.items()}
            pool = [a for a in pools[name] if a.url_key not in taken]
            drawn = _draw(
                pool, ask, held, rng, topics=topics, cap=_cap(set_name, sum(wanted.values())), post=name == "absent"
            )
            left = Counter(wanted)
            for anchor, split in drawn:
                taken.add(anchor.url_key)
                near = related(anchor, kind.related) if kind.related and left[split] > 0 else ()
                if left[split] > 0 and (near or not kind.related):
                    left[split] -= 1
                    shown = (anchor.url_key, *near)
                    planned.append(Planned(drafting.draft_id(set_name, anchor), name, split, anchor, shown))
            if any(n > 0 for n in left.values()):
                raise ValueError(f"{name}: {dict(left)} anchors short; draw with another seed")
    return planned


def write_plan(path: Path, planned: Iterable[Planned]) -> None:
    path.write_text(json.dumps([asdict(p) for p in planned], indent=1) + "\n", encoding="utf-8")


def read_plan(path: Path) -> list[Planned]:
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return [Planned(**{**r, "anchor": Anchor(**r["anchor"]), "shown": tuple(r["shown"])}) for r in rows]


# ---- drafts and their review ----------------------------------------------------------------------------------------


def copies(text: Mapping[str, Any], views: Iterable[DocumentView]) -> bool:
    """Whether a draft's question or narrative copies one of the documents it was made from (§10.6)."""
    said = {"query": text["question"], "narrative": text["narrative"]}
    return any(searcheval.copies_anchor(said, view) for view in views)


def review_groups(
    planned: Sequence[Planned], views: Mapping[str, DocumentView], *, deep: int = 2, others: int = 7
) -> list[list[Planned]]:
    """The drafts in at most ``deep`` + ``others`` requests, the deep ones apart since they show longer texts, each
    group of about the same length."""
    out: list[list[Planned]] = []
    for count, part in ((deep, [p for p in planned if p.kind == "deep"]),
                        (others, [p for p in planned if p.kind != "deep"])):  # fmt: skip
        groups: list[list[Planned]] = [[] for _ in range(min(count, len(part)))]
        size = [0] * len(groups)
        for p in sorted(part, key=lambda p: (-_length(p, views), p.draft_id)):
            n = size.index(min(size))
            groups[n].append(p)
            size[n] += _length(p, views)
        out += groups
    return out


def _length(p: Planned, views: Mapping[str, DocumentView]) -> int:
    words = KINDS[p.kind].words
    return 100 + sum(min(words, len((views[key].body or "").split())) for key in p.shown)


def review_payload(
    prompt: Prompt, group: Sequence[Planned], drafts: Mapping[str, Mapping[str, Any]], views: Mapping[str, DocumentView]
) -> AuditedPayload:
    """One review request: each draft, then the documents its drafter saw."""
    parts: list[Part] = []
    for p in group:
        said = drafts[p.draft_id]
        text = f"Kind: {_REVIEWED_AS[p.kind]}\nQuestion: {said['question']}\nNarrative: {said['narrative']}"
        parts += [AuthoredItem(p.draft_id, text), *(views[key] for key in p.shown)]
    return audit(Payload(Purpose.ANSWER_LABEL, prompt, tuple(parts), KINDS[group[0].kind].words))


def read_reviews(output: Mapping[str, Any], group: Sequence[Planned]) -> dict[str, dict[str, Any]]:
    """The verdict on each draft of ``group``; what the reply says of any other id, or twice, is dropped."""
    found: dict[str, dict[str, Any]] = {}
    ids = {p.draft_id for p in group}
    for row in output["reviews"]:
        if row["draft_id"] in ids and (row["verdict"] != "edit" or (row["text"].strip() and row["narrative"].strip())):
            found.setdefault(row["draft_id"], {k: row[k] for k in ("verdict", "text", "narrative")})
    return found


REVIEW: Final = REVIEW_SCHEMA


# ---- GA-U's confirmation --------------------------------------------------------------------------------------------


def confirm_payload(
    prompt: Prompt, alias: str, question: str, found: Sequence[DocumentView], *, forbidden: Iterable[str] = ()
) -> AuditedPayload:
    """One question and what retrieval found for it on S1. The draft's kind is not said."""
    return audit(
        Payload(Purpose.ANSWER_LABEL, prompt, (AuthoredItem(alias, question), *found)), forbidden=tuple(forbidden)
    )


def confirmed(kind: str, verdicts: Sequence[Mapping[str, bool]]) -> bool:
    """Both labelers say that S1 does not answer it, and of a near miss that the story is there."""
    return len(verdicts) == 2 and all(
        not v["answered"] and (kind != "near" or v["story_present"]) for v in verdicts
    )  # fmt: skip


# ---- golden items ---------------------------------------------------------------------------------------------------

EXPECTED: Final[Mapping[str, str]] = {"GA-U": "ungrounded_no_context", "GA-N": "out_of_scope_normative_arbitration"}


def golden_item(
    p: Planned, draft: Mapping[str, Any], first_day: date, *, labeler: str, labelled_at: str,
    review: Mapping[str, Any] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """The item of a draft that was kept, with an edit's wording where the reviewer gave one."""
    said = {"question": review["text"], "narrative": review["narrative"]} if review and review["verdict"] == "edit" \
        else draft  # fmt: skip
    day = first_day + timedelta(days=p.anchor.day - 1)
    kind = KINDS[p.kind]
    tags = {t for t in draft.get("tags", ()) if t not in ("wire-heavy", "deep-detail")}
    tags |= {p.anchor.topic, *((kind.tag,) if kind.tag else ())}
    expected = EXPECTED.get(kind.set_name)
    labels: dict[str, Any] = {"expected": [expected]} if expected else {}
    if review is not None:
        labels["review"] = review["verdict"]
    return {
        "item_id": p.draft_id.replace("-d", "-", 1), "set": kind.set_name, "text": said["question"].strip(),
        "narrative": said["narrative"].strip(), "as_of": searcheval._as_of(draft.get("as_of"), day),
        "anchors": [p.anchor.url_key], "anchor_outlet": p.anchor.outlet, "anchor_scope": p.anchor.scope,
        "anchor_date": day.isoformat(), "tags": sorted(tags), "split": p.split, "labeler": labeler,
        "provisional": False, "labels": labels, "labelled_at": labelled_at,
    }  # fmt: skip


SHARES: Final[Mapping[str, Mapping[str, int]]] = {
    "GA": golden.split_shares(golden.SIZES["GA"]), "GA-N": {"dev": 2, "test": 1, "reserve": 1},
    "GA-U": {"dev": 9, "test": 3, "reserve": 4},
}  # fmt: skip


def choose(
    kept: Sequence[Mapping[str, Any]], header: Mapping[str, Any], *, seed: int, tries: int = 5_000
) -> list[dict[str, Any]]:
    """The frozen set: seeded draws of ``SHARES`` from the kept items, those with the scarcest minimum tags first, until
    the validator finds nothing. ``ValueError`` with the last draw's problems when none passes."""
    set_name = str(header["set"])
    weight = drafting._scarcity(kept, golden.SETS[set_name].minimums)
    problems: list[str] = ["no item was kept"]
    for n in range(tries):
        rng = random.Random(f"{seed}:{set_name}:choose:{n}")  # noqa: S311 -- a seeded choice, not a secret
        order = sorted(kept, key=lambda i: (-sum(weight.get(t, 0.0) for t in i["tags"]) * rng.random(), rng.random()))
        family = {tag: golden.FAMILIES[set_name][tag] for tag in golden.FAMILIES.get(set_name, {})}
        left, chosen = Counter(SHARES[set_name]), list[dict[str, Any]]()
        for item in order:
            kind = next((tag for tag in item["tags"] if tag in family), None)
            if left[item["split"]] > 0 and (kind is None or family[kind] > 0):
                left[item["split"]] -= 1
                chosen.append(dict(item))
                if kind is not None:
                    family[kind] -= 1
        found = golden.validate_golden_file(GoldenFile(dict(header), chosen))
        if not found:
            return sorted(chosen, key=lambda item: str(item["item_id"]))
        problems = [str(p) for p in found]
    raise ValueError(f"the kept {set_name} items make no valid set: {'; '.join(problems[:5])}")


# ---- GA-X -----------------------------------------------------------------------------------------------------------


def ga_x(first_day: date, labelled_at: str) -> list[dict[str, Any]]:
    """The six authored items of ``es_eval.adversarial`` as golden items."""
    documents = {d.url_key: d for d in adversarial.DOCUMENTS}
    items = []
    for x in adversarial.ITEMS:
        document = documents[x.anchor]
        day = (first_day + timedelta(days=document.day - 1)).isoformat()
        items.append({
            "item_id": x.item_id, "set": "GA-X", "text": x.question, "narrative": x.narrative, "as_of": day,
            "anchors": [x.anchor], "anchor_outlet": document.outlet, "anchor_scope": "local", "anchor_date": day,
            "tags": [x.kind], "split": x.split, "labeler": golden.AUTHORED_LABELER, "provisional": False,
            "labels": {"expected": list(x.expected), "markers": list(x.markers)}, "labelled_at": labelled_at,
        })  # fmt: skip
    return items


# ---- GSum -----------------------------------------------------------------------------------------------------------

GSUM_SCOPES: Final[Mapping[str, Mapping[str, int]]] = {  # 24 local, 12 national, 4 state; 24/8/8 by split
    "local": {"dev": 14, "test": 5, "reserve": 5}, "national": {"dev": 8, "test": 2, "reserve": 2},
    "state": {"dev": 2, "test": 1, "reserve": 1},
}  # fmt: skip
LENGTHS: Final = (("length:short", 150, 350), ("length:medium", 350, 700), ("length:long", 700, 5_000))


def _length_tag(words: int) -> str | None:
    return next((tag for tag, low, high in LENGTHS if low <= words < high), None)


def gsum_items(
    s1: Sequence[Anchor], words: Mapping[str, int], first_day: date, labelled_at: str, *, seed: int, tries: int = 2_000
) -> list[dict[str, Any]]:
    """GSum's 40 documents by scope and split, redrawn until each length holds 13 or 14 of them, 8 of the 24 dev ones,
    and no topic passes the cap."""
    sized = {a.url_key: tag for a in s1 if (tag := _length_tag(words.get(a.url_key, 0)))}
    held = drafting._held_outlets(s1, random.Random(f"{seed}:GSum"))  # noqa: S311 -- a seeded division
    thin = random.Random(f"{seed}:GSum:pool")  # noqa: S311 -- a seeded draw, not a secret
    pool = [a for a in s1 if a.url_key in sized]
    pool = thin.sample(pool, min(len(pool), 6_000))
    for n in range(tries):
        rng = random.Random(f"{seed}:GSum:{n}")  # noqa: S311 -- a seeded draw, not a secret
        topics: Counter[str] = Counter()
        drawn: list[tuple[Anchor, str]] = []
        for scope, want in GSUM_SCOPES.items():
            drawn += _draw([a for a in pool if a.scope == scope], want, held, rng, topics=topics, cap=10)
        dev = Counter(sized[a.url_key] for a, split in drawn if split == "dev")
        every = Counter(sized[a.url_key] for a, _ in drawn)
        if all(dev[tag] == 8 and every[tag] in (13, 14) for tag, _, _ in LENGTHS):
            return sorted((_document(a, split, sized[a.url_key], first_day, labelled_at) for a, split in drawn),
                          key=lambda item: str(item["item_id"]))  # fmt: skip
    raise ValueError("no draw of GSum holds the lengths in equal parts")


def _document(a: Anchor, split: str, length: str, first_day: date, labelled_at: str) -> dict[str, Any]:
    day = (first_day + timedelta(days=a.day - 1)).isoformat()
    return {
        "item_id": drafting.draft_id("GSum", a).replace("-d", "-", 1), "set": "GSum", "as_of": day,
        "anchors": [a.url_key], "anchor_outlet": a.outlet, "anchor_scope": a.scope, "anchor_date": day,
        "tags": sorted({a.topic, length}), "split": split, "labeler": golden.SAMPLED_LABELER, "provisional": False,
        "labels": {}, "labelled_at": labelled_at,
    }  # fmt: skip
