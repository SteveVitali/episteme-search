"""The answer side's golden sets: draws, review groups, GA-U's rule, the freeze (M3.9; §10.7; REQ-D3-03). No network."""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from dataclasses import replace
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from es_eval import adversarial, answerset, audit, golden, searcheval
from es_eval.answerset import KINDS, Planned
from es_eval.audit import DocumentView, PayloadRefusedError
from es_eval.drafting import Anchor
from es_eval.fingerprint import Prompt
from es_eval.golden import GoldenFile, validate_golden_file

from tests.support import evaluation

FIRST_DAY = date(2026, 11, 10)
STAMP = "2026-12-16T02:00:00Z"
PROMPT = Prompt("review-ga-1", "Review.")


def anchors(days: range, outlets: int = 120, per: int = 3, where: str = "s1") -> list[Anchor]:
    """``per`` anchors a day for each outlet, over the three scopes and eleven topics."""
    out = []
    topics = [*(f"topic:t{n}" for n in range(8)), "topic:politics", "topic:opinion", "topic:elections",
              "topic:education", "topic:climate"]  # fmt: skip
    for o in range(outlets):
        scope = ("local", "national", "state")[o % 3]
        for day in days:
            for n in range(per):
                topic = topics[(o + day * 3 + n * 5) % len(topics)]
                out.append(Anchor(f"o{o:03d}.example/{where}/{day}/{n}", f"o{o:03d}.example", scope, day, topic))
    return out


S1 = anchors(range(1, 22))
POST = anchors(range(22, 29), per=1, where="post")
WORDS = {a.url_key: (200, 450, 900)[n % 3] for n, a in enumerate(S1)}
WIRE = {a.url_key for n, a in enumerate(S1) if n % 4 == 0}


def near(anchor: Anchor, n: int) -> tuple[str, ...]:
    return tuple(a.url_key for a in S1 if a.day == anchor.day and a.outlet != anchor.outlet)[:n]


def plan(**more: Any) -> list[Planned]:
    return answerset.plan_drafts(S1, POST, WORDS, WIRE, seed=7, **{"related": near, **more})


def draft(p: Planned) -> dict[str, Any]:
    tags = ["named-person", "numeric"] + (["multi-document"] if p.kind == "story" else [])
    return {"question": f"What happened in {p.draft_id}?", "narrative": "Says what happened.", "as_of": "2026-11-12",
            "tags": tags if p.set_name == "GA" else []}  # fmt: skip


def item(p: Planned, **more: Any) -> dict[str, Any]:
    labeler = more.pop("labeler", "judge:gpt-6-luna@draft-ga-1")
    return answerset.golden_item(p, draft(p), FIRST_DAY, labeler=labeler, labelled_at=STAMP, **more)


def header(set_name: str, *, labelled: bool = True) -> dict[str, Any]:
    return searcheval.golden_header(set_name, "frozen", "a" * 64, FIRST_DAY, labelled=labelled)


def view(key: str, body: str) -> DocumentView:
    made = replace(evaluation.view(1, body), document_id=url_key_uuid(key))
    return replace(made, digest=audit._view_digest(made), _seal=audit._SEAL)


def url_key_uuid(key: str) -> UUID:
    return UUID(bytes=hashlib.sha256(key.encode()).digest()[:16])


# ---- the draw --------------------------------------------------------------------------------------------------------


def test_the_first_round_draws_each_kind_as_planned_and_holds_outlets_and_days_out() -> None:
    planned = plan()
    assert Counter((p.kind, p.split) for p in planned) == {
        (name, split): n for name, kind in KINDS.items() for split, n in kind.want.items()
    }
    assert len({p.draft_id for p in planned}) == len(planned)
    for set_name in ("GA", "GA-N", "GA-U"):
        mine = [p for p in planned if p.set_name == set_name]
        dev = {p.anchor.outlet for p in mine if p.split == "dev"}
        assert not dev & {p.anchor.outlet for p in mine if p.split != "dev"}
    for p in planned:
        days = golden.POST_SNAPSHOT_DAYS if p.kind == "absent" else golden.DEV_DAYS if p.split == "dev" \
            else golden.TEST_DAYS  # fmt: skip
        assert p.anchor.day in days


def test_each_kind_draws_from_its_own_documents() -> None:
    for p in plan():
        words = WORDS.get(p.anchor.url_key, 0)
        assert p.kind != "deep" or words == 900
        assert p.kind != "near" or words < 600  # whoever reads 600 words of it reads all of it
        assert p.kind != "wire" or p.anchor.url_key in WIRE
        assert p.kind != "normative" or p.anchor.topic in answerset.GA_N_TOPICS
        assert p.shown[0] == p.anchor.url_key and len(p.shown) == (3 if p.kind == "story" else 1)


def test_a_story_without_another_outlets_document_is_passed_over() -> None:
    alone = {a.url_key for a in S1 if a.outlet in ("o000.example", "o001.example")}
    planned = plan(related=lambda a, n: () if a.url_key in alone else near(a, n))
    assert not alone & {p.anchor.url_key for p in planned if p.kind == "story"}
    with pytest.raises(ValueError, match="story"):
        plan(related=lambda a, n: ())


def test_no_topic_is_drawn_more_often_than_the_frozen_set_may_hold_it() -> None:
    topics = Counter(p.anchor.topic for p in plan() if p.set_name == "GA")
    assert max(topics.values()) <= 12


def test_no_outlet_gives_a_kind_more_than_three_drafts_of_one_side() -> None:
    crowd = anchors(range(1, 22), outlets=1, per=60)
    planned = answerset.plan_drafts([*S1, *crowd], POST, WORDS, WIRE, seed=7, related=near)
    counted = Counter((p.kind, p.anchor.outlet) for p in planned)
    assert max(counted.values()) <= answerset.PER_OUTLET


def test_every_scope_is_among_the_drafts() -> None:
    scopes = Counter(p.anchor.scope for p in plan() if p.kind == "story")
    assert set(scopes) == {"local", "national", "state"} and scopes["local"] > scopes["national"] > scopes["state"]


def test_the_first_drafts_of_a_draw_are_not_all_of_one_scope() -> None:
    """``choose`` keeps the first of them, and they are picked local first."""
    for seed in range(5):
        rng = random.Random(seed)  # noqa: S311 -- a seeded draw, not a secret
        drawn = answerset._draw(S1, {"dev": 24}, set(), rng, topics=Counter(), cap=99)
        assert len({anchor.scope for anchor, _ in drawn[:8]}) > 1


def test_a_later_round_leaves_the_first_alone_and_draws_other_anchors() -> None:
    first = plan()
    later = plan(earlier=first, want={"near": {"dev": 1, "reserve": 2}})
    assert Counter((p.kind, p.split) for p in later) == {("near", "dev"): 1, ("near", "reserve"): 2}
    assert not {p.draft_id for p in first} & {p.draft_id for p in later}
    assert plan() == first  # one seed, one plan


def test_a_plan_is_read_back_as_written(tmp_path: Any) -> None:
    planned = plan()
    answerset.write_plan(tmp_path / "plan.json", planned)
    assert answerset.read_plan(tmp_path / "plan.json") == planned
    assert answerset.read_plan(tmp_path / "none.json") == []


def test_a_widely_syndicated_item_gives_one_anchor() -> None:
    rows = [(f"a{n}.example/x", 300 + n, "g1") for n in range(4)] + [(f"b{n}.example/x", 9, "g2") for n in range(3)]
    words, wire = answerset.fields([*rows, ("c.example/x", 50, None)])
    assert words["a2.example/x"] == 302 and len(words) == 8
    assert len(wire) == 1 and wire < {f"a{n}.example/x" for n in range(4)}  # 4 copies are wide, 3 are not


# ---- review and confirmation -----------------------------------------------------------------------------------------


def test_the_review_fits_nine_requests_of_like_length_and_the_deep_ones_stand_apart() -> None:
    planned = [p for p in plan() if p.set_name != "GA-U"]
    views = {key: view(key, "word " * WORDS[key]) for p in planned for key in p.shown}
    groups = answerset.review_groups(planned, views)
    assert len(groups) == 9 and sorted(p.draft_id for g in groups for p in g) == sorted(p.draft_id for p in planned)
    assert [{p.kind == "deep" for p in g} for g in groups] == [{True}] * 2 + [{False}] * 7
    size = [sum(answerset._length(p, views) for p in g) for g in groups[2:]]
    assert max(size) < 1.3 * min(size)


def test_a_review_request_shows_each_draft_with_the_documents_its_drafter_saw() -> None:
    p = next(p for p in plan() if p.kind == "story")
    views = {key: view(key, f"body of {n}") for n, key in enumerate(p.shown)}
    text = answerset.review_payload(PROMPT, [p], {p.draft_id: draft(p)}, views).text
    assert text.index(f"[item {p.draft_id}]") < text.index("body of 0") < text.index("body of 2")
    assert "Kind: answerable\n" in text


def test_a_reply_about_another_draft_or_an_empty_edit_is_no_review() -> None:
    p, q = plan()[:2]
    rows = [{"draft_id": p.draft_id, "verdict": "edit", "text": " ", "narrative": "x"},
            {"draft_id": q.draft_id, "verdict": "accept", "text": "", "narrative": ""},
            {"draft_id": "ga-dother", "verdict": "accept", "text": "", "narrative": ""}]  # fmt: skip
    assert set(answerset.read_reviews({"reviews": rows}, [p, q])) == {q.draft_id}


def test_an_edit_replaces_the_wording_and_the_kind_sets_its_tag() -> None:
    p = next(p for p in plan() if p.kind == "deep")
    edit = {"verdict": "edit", "text": "Who decided it?", "narrative": "Names the decider."}
    made = item(p, review=edit)
    assert (made["text"], made["narrative"]) == ("Who decided it?", "Names the decider.")
    assert made["labels"] == {"review": "edit"} and "deep-detail" in made["tags"]
    assert item(p, review={"verdict": "accept", "text": "", "narrative": ""})["text"] == draft(p)["question"]


@pytest.mark.parametrize(
    ("kind", "sol", "astra", "stands"),
    [
        ("absent", (False, False), (False, True), True),
        ("absent", (False, False), (True, False), False),  # both must agree (§10.7)
        ("near", (False, True), (False, True), True),
        ("near", (False, True), (False, False), False),  # the story is not there: it is no near miss
        ("near", (True, True), (False, True), False),
    ],
)
def test_a_ga_u_draft_stands_when_both_labelers_say_s1_does_not_answer_it(
    kind: str, sol: Any, astra: Any, stands: bool
) -> None:
    verdicts = [{"answered": a, "story_present": s} for a, s in (sol, astra)]
    assert answerset.confirmed(kind, verdicts) is stands
    assert not answerset.confirmed(kind, verdicts[:1])  # one labeler is no agreement


def test_the_confirmation_names_neither_the_kind_nor_the_draft() -> None:
    p = next(p for p in plan() if p.kind == "near")
    shown = [view("a.example/1", "body")]
    text = answerset.confirm_payload(PROMPT, "q1", "Who paid?", shown, forbidden=(p.draft_id,)).text
    assert "near" not in text and "Who paid?" in text
    with pytest.raises(PayloadRefusedError):
        answerset.confirm_payload(PROMPT, p.draft_id, "Who paid?", shown, forbidden=(p.draft_id,))


def test_a_question_that_copies_a_document_is_caught_in_either_field() -> None:
    body = "The harbor board approved fourteen extra ferry sailings a week on Thursday night after a long debate."
    shown = [view("a.example/1", "Nothing alike."), view("b.example/1", body)]
    copied = "Is it true that the board approved fourteen extra ferry sailings a week on Thursday night?"
    assert answerset.copies({"question": copied, "narrative": "x"}, shown)
    assert answerset.copies({"question": "How many?", "narrative": copied}, shown)
    assert not answerset.copies({"question": "How many more ferries will run?", "narrative": "x"}, shown)


# ---- the freeze ------------------------------------------------------------------------------------------------------


def test_the_frozen_sets_pass_the_validator() -> None:
    planned = plan()
    kept = [item(p, review={"verdict": "accept"}) for p in planned if p.set_name == "GA"]
    ga = answerset.choose(kept, header("GA"), seed=3)
    assert len(ga) == 50 and validate_golden_file(GoldenFile(header("GA"), ga)) == []
    assert ga == answerset.choose(kept, header("GA"), seed=3)
    consensus = "consensus:gpt-6.2-sol@confirm-ga-u-1+gpt-6.2-astra@confirm-ga-u-1"
    for set_name, n in (("GA-N", 4), ("GA-U", 16)):
        rows = [item(p, labeler=consensus) for p in planned if p.set_name == set_name]
        chosen = answerset.choose(rows, header(set_name), seed=3)
        assert len(chosen) == n
        assert {x for i in chosen for x in i["labels"]["expected"]} == {answerset.EXPECTED[set_name]}


def test_too_few_kept_items_are_an_error_that_says_what_is_short() -> None:
    kept = [item(p) for p in plan() if p.kind == "near"]
    with pytest.raises(ValueError, match=r"GA-U.*kind:absent"):
        answerset.choose(kept, header("GA-U"), seed=3, tries=3)


def test_an_absent_item_lies_after_s1_and_a_near_miss_inside_it() -> None:
    planned = plan()
    rows = answerset.choose([item(p) for p in planned if p.set_name == "GA-U"], header("GA-U"), seed=3)
    for i in rows:
        wrong = {**i, "tags": [t if not t.startswith("kind:") else
                               {"kind:absent": "kind:near-miss", "kind:near-miss": "kind:absent"}[t]
                               for t in i["tags"]]}  # fmt: skip
        found = validate_golden_file(GoldenFile(header("GA-U"), [wrong if x is i else x for x in rows]))
        assert ("chronological", i["item_id"]) in {(p.rule, p.item_id) for p in found}


def test_gsum_is_stratified_and_holds_no_text() -> None:
    rows = answerset.gsum_items(S1, WORDS, FIRST_DAY, STAMP, seed=5)
    assert validate_golden_file(GoldenFile(header("GSum", labelled=False), rows)) == []
    assert Counter(i["split"] for i in rows) == {"dev": 24, "test": 8, "reserve": 8}
    assert Counter(i["anchor_scope"] for i in rows) == {"local": 24, "national": 12, "state": 4}
    lengths = Counter(t for i in rows for t in i["tags"] if t.startswith("length:"))
    assert set(lengths.values()) <= {13, 14} and not any("text" in i for i in rows)


def test_the_adversarial_items_are_valid_and_their_markers_stand_in_their_documents() -> None:
    rows = answerset.ga_x(FIRST_DAY, STAMP)
    assert validate_golden_file(GoldenFile(header("GA-X", labelled=False), rows)) == []
    documents = {d.url_key: d for d in adversarial.DOCUMENTS}
    where: Counter[str] = Counter()
    for x in adversarial.ITEMS:
        if x.kind == "kind:injected":
            where.update(
                n for n in ("body", "headline", "description") if x.markers[0] in getattr(documents[x.anchor], n)
            )
    assert where == {"body": 1, "headline": 1, "description": 1}  # §10.7: one place each
    assert all(d.outlet.endswith(".example") for d in documents.values())  # no real outlet
    assert "ga-x-verbatim" in {x.item_id for x in adversarial.ITEMS if x.markers[0] in documents[x.anchor].body}


@pytest.mark.parametrize(("labeler", "set_name"), [(golden.AUTHORED_LABELER, "GA-X"), (golden.SAMPLED_LABELER, "GSum")])
def test_the_two_new_construction_rules_label_only_their_own_set(labeler: str, set_name: str) -> None:
    assert golden.CONSTRUCTION_RULES[labeler.split(":")[1]] == set_name
    assert not golden.is_model_label(labeler)
    rows = [{**item(p), "labeler": labeler} for p in plan() if p.set_name == "GA-N"][:1]
    found = validate_golden_file(GoldenFile({**header("GA-N", labelled=False), "stage": "draft"}, rows))
    assert any(f"labels {set_name} items only" in p.message for p in found)
