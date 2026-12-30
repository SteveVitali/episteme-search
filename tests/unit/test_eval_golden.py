"""Golden files, the tier-1 validator, the banner and the ``GoldenExample`` mapping (spec Part 10 §10.7, §10.12 tier 1;
REQ-D3-04, REQ-D3-05, REQ-F3-08). No network."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from es_eval import golden, golden_example
from es_eval.golden import BANNER, GoldenFile, Problem, parse_labeler, report_banner, validate_golden_file

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "golden"


def _load(name: str) -> GoldenFile:
    return golden.read_golden_file(FIXTURES / f"{name}.jsonl")


def _rules(problems: list[Problem]) -> set[str]:
    return {problem.rule for problem in problems}


# ---- AC 2: the validator's split rules ----------------------------------------------------------------------------


def test_the_valid_fixture_passes() -> None:
    assert golden.validate_file(FIXTURES / "valid_gs_t.jsonl") == []


@pytest.mark.parametrize(
    ("fixture", "rule", "item_id"),
    [
        ("outlet_overlap", "outlet-holdout", "gst-007"),
        ("non_chronological", "chronological", "gst-002"),
        ("reserve_under_20", "reserve-share", ""),
    ],
)
def test_the_validator_fails_each_split_fixture(fixture: str, rule: str, item_id: str) -> None:
    problems = golden.validate_file(FIXTURES / f"{fixture}.jsonl")
    assert [(p.rule, p.item_id) for p in problems] == [(rule, item_id)], problems


@pytest.mark.parametrize(
    "second_anchor",
    [
        "north-ledger.example/2026/09/03/story-9",  # a dev item's outlet, as a GA item's second anchor
        "news.north-ledger.example/2026/09/03/story-9",  # a subdomain of that outlet
    ],
)
def test_every_anchor_of_a_held_out_item_is_held_out(second_anchor: str) -> None:
    valid = _load("valid_gs_t")
    items = copy.deepcopy(valid.items)
    held = next(item for item in items if item["split"] == "test")
    held["anchors"].append(second_anchor)
    problems = validate_golden_file(GoldenFile(valid.header, items))
    assert [(p.rule, p.item_id) for p in problems] == [("outlet-holdout", held["item_id"])], problems


def test_the_reserve_boundary_is_20_percent() -> None:
    valid = _load("valid_gs_t")
    assert sum(item["split"] == "reserve" for item in valid.items) * 5 == len(valid.items)  # exactly 20%: passes
    grown = copy.deepcopy(valid.items)
    extra = copy.deepcopy(grown[0])
    extra["item_id"] = "gst-011"
    grown.append(extra)
    assert _rules(validate_golden_file(GoldenFile(valid.header, grown))) == {"reserve-share"}  # 2 of 11


def test_a_test_item_in_the_dev_days_and_a_gs_u_item_inside_s1_are_refused() -> None:
    valid = _load("valid_gs_t")
    items = copy.deepcopy(valid.items)
    items[6]["anchor_date"] = "2026-09-14"  # a test item on day 14
    assert _rules(validate_golden_file(GoldenFile(valid.header, items))) == {"chronological"}
    gs_u = _as_set(valid, "GS-U")
    assert validate_golden_file(gs_u) == []  # GS-U carries no reserve and no day cut (§10.7 "Exempt")
    gs_u.items[0]["anchor_date"] = "2026-09-21"  # S1's last day: not after the snapshot
    assert _rules(validate_golden_file(gs_u)) == {"chronological"}


def _as_set(source: GoldenFile, set_name: str) -> GoldenFile:
    header = {**source.header, "set": set_name}
    items = []
    rule = golden.SETS[set_name]
    for item in copy.deepcopy(source.items):
        item["set"] = set_name
        for key in ("text", "narrative"):
            if getattr(rule, key) == "forbidden":
                item.pop(key)
        if set_name == "GS-K":
            item["labels"] = {"mode": "headline"}
            item["labeler"] = golden.GS_K_LABELER  # §10.7 as amended (Q-105): GS-K is labelled by construction
            item.pop("settlement", None)
        if set_name == "GS-U":
            item["anchor_date"] = "2026-09-25"  # S1 day 25: the week after the snapshot
        items.append(item)
    if set_name == "GS-K":
        header.pop("banner", None)  # construction labels alone are no model labels
    return GoldenFile(header, items)


# ---- AC 1: the schema, the labeler vocabulary, the banner ---------------------------------------------------------


@pytest.mark.parametrize(
    ("labeler", "kind"),
    [
        ("judge:gpt-6-luna@rel-v1", "judge"),
        ("judge:gpt-6.1-terra@faith-v2", "judge"),
        ("reference:claude-opus-5.5-xhigh@ref-v1", "reference"),
        ("consensus:gpt-6.2-astra+gpt-6.2-sol", "consensus"),
        ("consensus:gpt-6.2-astra@lab-v1+gpt-6.2-sol@lab-v1", "consensus"),
        ("operator", "operator"),
        ("construction:anchor-syndication-group", "construction"),
        ("construction:headline-match", None),  # the rule registry is closed (Q-105)
        ("construction:", None),
        ("construction:Anchor-Syndication-Group", None),
        ("reference:claude-opus-5.5-high@ref-v1", None),  # the reference is Opus 5.5 at xhigh only
        ("judge:gpt-6-luna", None),  # no prompt version
        ("consensus:gpt-6.2-sol+gpt-6.2-sol", None),  # one labeler is not a consensus
        ("human", None),
        ("Operator", None),
    ],
)
def test_the_labeler_vocabulary(labeler: str, kind: str | None) -> None:
    parsed = parse_labeler(labeler)
    assert (parsed[0] if parsed else None) == kind


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda i: i.update(anchors=["doc_0190a3b4c5d6"]), "never named by doc_ id"),
        (lambda i: i.update(anchors=["https://north-ledger.example/x"]), "no scheme"),
        (lambda i: i.update(headline="A headline"), "unknown fields ['headline']"),
        (lambda i: i.pop("provisional"), "missing ['provisional']"),
        (lambda i: i.update(labeler="judge:gpt-6-luna"), "labeler:"),
        (lambda i: i.update(split="train"), "split: one of"),
        (lambda i: i.update(anchor_scope="regional"), "anchor_scope"),
        (lambda i: i.update(labelled_at="2026-09-25"), "labelled_at"),
        (lambda i: i.update(settlement="x"), "only an operator label"),
        (lambda i: i.pop("narrative"), "narrative: required in GS-T"),
        (lambda i: i.update(tags=["Local"]), "kebab-case"),
        (lambda i: i.update(anchor_outlet="elsewhere.example"), "not the outlet of the first anchor"),
        (lambda i: i.update(labels={"grade": 2, "body": "words"}), "name article text"),
        (lambda i: i.update(labels={"why": [{"html": "<div>"}]}), "name article text"),
    ],
)
def test_the_schema_refuses_a_malformed_item(change: Any, message: str) -> None:
    valid = _load("valid_gs_t")
    items = copy.deepcopy(valid.items)
    change(items[0])
    problems = validate_golden_file(GoldenFile(valid.header, items))
    assert problems and all(p.rule == "schema" for p in problems)
    assert any(message in p.message for p in problems), problems


def test_a_known_item_set_commits_no_query_text_and_names_its_mode() -> None:
    gs_k = _as_set(_load("valid_gs_t"), "GS-K")
    assert validate_golden_file(gs_k) == []
    outside = copy.deepcopy(gs_k)
    outside.items[0]["anchor_date"] = "2026-09-22"  # S1 day 22: after the snapshot
    assert [(p.rule, p.item_id) for p in validate_golden_file(outside)] == [("chronological", "gst-001")]
    gs_k.items[0]["text"] = "Council approves ferry schedule"  # a headline as query text
    assert any("not allowed in GS-K" in p.message for p in validate_golden_file(gs_k))
    gs_k.items[0].pop("text")
    gs_k.items[0]["labels"] = {}
    assert any("labels.mode" in p.message for p in validate_golden_file(gs_k))


def test_an_operator_label_needs_its_settlement() -> None:
    valid = _load("valid_gs_t")
    items = copy.deepcopy(valid.items)
    operator = next(item for item in items if item["labeler"] == "operator")
    operator.pop("settlement")
    assert any("settlement" in p.message for p in validate_golden_file(GoldenFile(valid.header, items)))


def test_a_file_with_model_labels_carries_the_banner_and_only_such_a_file() -> None:
    valid = _load("valid_gs_t")
    unbannered = {k: v for k, v in valid.header.items() if k != "banner"}
    assert _rules(validate_golden_file(GoldenFile(unbannered, valid.items))) == {"banner"}
    operator_only = copy.deepcopy(valid.items)
    for item in operator_only:
        item["labeler"] = "operator"
        item["settlement"] = "settled by the operator"
    assert _rules(validate_golden_file(GoldenFile(valid.header, operator_only))) == {"banner"}
    assert validate_golden_file(GoldenFile(unbannered, operator_only)) == []


def test_a_report_with_model_labels_prints_the_banner_with_labelers_and_versions() -> None:
    labelers = golden.labelers_of(_load("valid_gs_t").items)
    line = report_banner(labelers)
    assert line is not None and line.startswith(BANNER)
    assert BANNER == "model-labelled, not human-validated"
    for labeler in ("judge:gpt-6-luna@rel-v1 (4)", "reference:claude-opus-5.5-xhigh@ref-v1 (4)",
                    "consensus:gpt-6.2-astra+gpt-6.2-sol (1)"):  # fmt: skip
        assert labeler in line
    assert "operator" not in line
    assert report_banner(["operator", "operator"]) is None


def test_a_header_is_checked() -> None:
    valid = _load("valid_gs_t")
    for change in ({"schema": "es-golden/2"}, {"stage": "final"}, {"manifest_sha256": "abc"}, {"version": 0}):
        assert _rules(validate_golden_file(GoldenFile({**valid.header, **change}, valid.items))) == {"schema"}


# ---- frozen sets: tag minimums and a held-out outlet per scope class ---------------------------------------------


def _style(n: int) -> str:
    """GS-T's query style of item ``n``: 35 keyword, 35 entity, 30 question, 20 agent (§10.7 "GS-T styles")."""
    bounds = [(35, "style:keyword"), (70, "style:entity"), (100, "style:question"), (120, "style:agent")]
    return next(style for bound, style in bounds if n <= bound)


def _frozen_gs_t(tag_counts: dict[str, int]) -> GoldenFile:
    """A 120-item GS-T (72 dev, 24 test, 24 reserve) whose items carry the tags in ``tag_counts`` and one query style
    each, in §10.7's composition (M1.8b's validator counts it)."""
    valid = _load("valid_gs_t")
    template = valid.items[0]
    items: list[dict[str, Any]] = []
    shares = [("dev", 72), ("test", 24), ("reserve", 24)]
    outlets = {"dev": golden.SCOPES, "test": golden.SCOPES, "reserve": golden.SCOPES}
    n = 0
    for split, count in shares:
        for i in range(count):
            n += 1
            scope = outlets[split][i % 3]
            outlet = f"{'d' if split == 'dev' else 'h'}-{scope}.example"
            day = 1 + i % 14 if split == "dev" else 15 + i % 7
            item = copy.deepcopy(template)
            item.update(
                item_id=f"gst-{n:03d}",
                anchors=[f"{outlet}/a/{n}"],
                anchor_outlet=outlet,
                anchor_scope=scope,
                anchor_date=f"2026-09-{day:02d}",
                split=split,
                tags=[tag for tag, k in tag_counts.items() if n <= k] + [_style(n)],
            )
            items.append(item)
    return GoldenFile({**valid.header, "stage": "frozen"}, items)


MINIMUMS = dict(golden.SETS["GS-T"].minimums)


def test_a_frozen_set_meeting_the_tag_minimums_passes() -> None:
    assert validate_golden_file(_frozen_gs_t(MINIMUMS)) == []


@pytest.mark.parametrize("tag", list(MINIMUMS))
def test_a_frozen_set_one_short_of_a_tag_minimum_fails(tag: str) -> None:
    problems = validate_golden_file(_frozen_gs_t({**MINIMUMS, tag: MINIMUMS[tag] - 1}))
    assert [(p.rule, p.message.split(":")[0]) for p in problems] == [("tag-minimum", tag)]


def test_a_frozen_set_holds_out_an_outlet_in_every_scope_class() -> None:
    frozen = _frozen_gs_t(MINIMUMS)
    for item in frozen.items:
        if item["split"] != "dev" and item["anchor_scope"] == "state":
            item["anchor_scope"], item["anchor_outlet"] = "local", "h-local.example"
            item["anchors"] = [f"h-local.example/a/{item['item_id']}"]
    problems = validate_golden_file(frozen)
    assert [(p.rule, p.message) for p in problems] == [("outlet-holdout", "no held-out outlet in scope class state")]


# ---- the tree: what is committed under eval/golden/ ---------------------------------------------------------------


def test_every_committed_golden_file_validates() -> None:
    assert golden.validate_tree(ROOT / "eval" / "golden") == {}


# ---- AC 1: the field mapping to GoldenExample ---------------------------------------------------------------------


def test_the_mapping_file_cites_the_h21_pin_and_its_readout_names_a_pinned_commit() -> None:
    mapping = golden_example.read_mapping()
    assert mapping["source"]["pin"] == "HUMAN-H21"
    readout = (ROOT / "docs" / "build" / "readouts" / "HUMAN-H21.md").read_text(encoding="utf-8")
    assert re.search(r"Pinned commit: [0-9a-f]{40}\b", readout)
    assert tuple(mapping["source"]["fields"]) == golden_example.GOLDEN_EXAMPLE_FIELDS
    assert tuple(mapping["fields"]) == golden_example.GOLDEN_EXAMPLE_FIELDS


def test_every_item_field_is_carried_by_some_golden_example_field() -> None:
    mapping = golden_example.read_mapping()
    carried = {source.split(".", 1)[1] for spec in mapping["fields"].values() for source in spec["from"]
               if source.startswith("item.")}  # fmt: skip
    assert carried == set(golden._REQUIRED) | set(golden._OPTIONAL)


def _examples(source: GoldenFile) -> list[dict[str, Any]]:
    return [golden_example.to_golden_example(item, source) for item in source.items]


@pytest.mark.parametrize("set_name", list(golden.SETS))
def test_every_item_exports_to_a_valid_golden_example_and_back(set_name: str) -> None:
    source = _as_set(_load("valid_gs_t"), set_name)
    assert validate_golden_file(source) == []
    for item, example in zip(source.items, _examples(source), strict=True):
        assert golden_example.golden_example_problems(example) == []
        assert json.loads(json.dumps(example)) == example  # the wire form is plain JSON
        back, header = golden_example.from_golden_example(example)
        assert back == item
        assert header == {k: source.header[k] for k in ("set", "version", "manifest_sha256", "s1_first_day")}


def test_the_mapping_file_describes_the_code() -> None:
    """Changing an item or header field the mapping file lists changes the GoldenExample field it names, and changing
    a field it does not list leaves that GoldenExample field as it was."""
    source = _load("valid_gs_t")
    mapping = golden_example.read_mapping()["fields"]
    item = next(i for i in source.items if i["labeler"] == "operator")
    base = golden_example.to_golden_example(item, source)
    changes: dict[str, Any] = {
        "item.item_id": "gst-999", "item.set": "GA", "item.text": "changed", "item.narrative": "changed",
        "item.as_of": "2026-09-30", "item.anchors": ["x.example/y"], "item.anchor_outlet": "x.example",
        "item.anchor_scope": "national", "item.anchor_date": "2026-09-03", "item.tags": ["numeric"],
        "item.split": "test", "item.labeler": "judge:gpt-6.1-terra@f-v1", "item.provisional": False,
        "item.labels": {"qrels": {}}, "item.labelled_at": "2026-09-26T00:00:00Z", "item.settlement": "changed",
        "header.manifest_sha256": "f" * 64, "header.s1_first_day": "2026-09-02", "header.version": 7,
    }  # fmt: skip
    for path, value in changes.items():
        scope, key = path.split(".", 1)
        changed_item = {**item, key: value} if scope == "item" else item
        changed_header = {**source.header, key: value} if scope == "header" else source.header
        example = golden_example.to_golden_example(changed_item, GoldenFile(changed_header, source.items))
        moved = {name for name in golden_example.GOLDEN_EXAMPLE_FIELDS if example[name] != base[name]}
        declared = {name for name, spec in mapping.items() if path in spec["from"]}
        assert moved == declared, path


def test_the_check_refuses_what_the_golden_example_type_refuses() -> None:
    source = _load("valid_gs_t")
    good = _examples(source)[6]  # a test item: held_out_eval
    assert golden_example.golden_example_problems(good) == []
    cases = [
        ("split", {**good["split"], "outlet_holdout": False}, "outlet-held-out"),
        ("input_ref", {**good["input_ref"], "world_snapshot_id": "wsn_short"}, "world_snapshot_id"),
        ("provenance", {**good["provenance"], "model_version": None}, "does not attribute"),
        ("provenance", {**good["provenance"], "labeling_method": "crowd"}, "outside the vocabulary"),
        ("adjudication", {**good["adjudication"], "status": "double_disagree_adjudicated"}, "adjudicator"),
        ("version", -1, "non-negative"),
    ]
    for key, value, message in cases:
        problems = golden_example.golden_example_problems({**good, key: value})
        assert any(message in p for p in problems), (key, problems)
    assert golden_example.golden_example_problems({k: v for k, v in good.items() if k != "label"}) == [
        "missing fields ['label']"
    ]


# ---- M1.8b AC-1: §10.7's composition on a frozen set, and the evaluation plan ------------------------------------


def _composition(golden_file: GoldenFile) -> list[str]:
    return [p.message for p in validate_golden_file(golden_file) if p.rule == "composition"]


def test_the_frozen_composition_is_checked_size_splits_styles_scope_and_topic() -> None:
    """REQ-D3-03: sizes, the 60/20/20 shares, GS-T's styles, local at least 30% and the 25% topic cap."""
    base = _frozen_gs_t(MINIMUMS)
    assert golden.split_shares(120) == {"dev": 72, "test": 24, "reserve": 24}
    assert golden.split_shares(50) == {"dev": 30, "test": 10, "reserve": 10}
    short = GoldenFile(base.header, base.items[:72] + base.items[73:])  # 119 with a test item gone: 72/23/24
    assert "GS-T holds 119 items; §10.7 plans at least 120" in _composition(short)
    assert "splits 72/23/24; 60/20/20 of 119 is 71/24/24" in _composition(short)
    restyled = copy.deepcopy(base)
    restyled.items[0]["tags"] = [t for t in restyled.items[0]["tags"] if not t.startswith("style:")]
    restyled.items[1]["tags"].append("style:agent")  # two styles on one item
    found = _composition(restyled)
    assert "gst-001: exactly one of ['style:agent', 'style:entity', 'style:keyword', 'style:question']" in found
    assert any(m.startswith("gst-002: exactly one") for m in found) and "style:keyword: 34 items, at least 35" in found
    national = copy.deepcopy(base)
    for item in national.items:
        if item["anchor_scope"] == "local" and item["split"] == "dev":
            item["anchor_scope"], item["anchor_outlet"] = "national", "d-national.example"
            item["anchors"] = [f"d-national.example/a/{item['item_id']}"]
    assert _composition(national) == ["local anchors 16 of 120; at least 30%"]
    topical = copy.deepcopy(base)
    for item in topical.items[:31]:
        item["tags"].append("topic:elections")
    assert _composition(topical) == ["topic:elections: 31 of 120 items; no topic passes 25% of a set"]
    topical.items[30]["tags"].remove("topic:elections")
    assert _composition(topical) == []  # 30 of 120 is exactly 25%


def test_a_draft_set_is_not_held_to_the_composition() -> None:
    base = _frozen_gs_t(MINIMUMS)
    draft = GoldenFile({**base.header, "stage": "draft"}, base.items[:10])
    assert _composition(draft) == []


def test_the_plan_prints_the_split_fields_and_counts() -> None:
    """REQ-A3-26: the evaluation plan names each item's split, its S1 day and the held-out outlets."""
    planned = golden.plan(_frozen_gs_t(MINIMUMS))
    assert planned["items"] == 120 and planned["splits"] == {"dev": 72, "test": 24, "reserve": 24}
    assert planned["held_out_outlets"] == {s: [f"h-{s}.example"] for s in ("local", "national", "state")}
    assert planned["problems"] == [] and planned["tags"]["style:agent"] == 20
    first = planned["split_fields"][0]
    assert first == {
        "item_id": "gst-001", "split": "dev", "anchor_date": "2026-09-01", "anchor_outlet": "d-local.example",
        "anchor_scope": "local", "tags": first["tags"], "s1_day": 1,
    }  # fmt: skip
    assert {f["s1_day"] for f in planned["split_fields"] if f["split"] != "dev"} == set(range(15, 22))
    assert "text" not in first and "narrative" not in first  # the plan prints no query text


# ---- Q-105 (v1.4; ADR-032): the construction labeler kind (M1.9a; REQ-D3-04 as amended, REQ-F3-08) -----------------


def test_a_construction_label_parses_to_its_rule_and_is_no_model_label() -> None:
    assert parse_labeler(golden.GS_K_LABELER) == ("construction", {"rule": "anchor-syndication-group"})
    assert golden.CONSTRUCTION_RULES == {  # one rule a set (GS-K: Q-105; GA-X and GSum: ADR-056)
        "anchor-syndication-group": "GS-K", "authored-item": "GA-X", "stratified-draw": "GSum",
    }  # fmt: skip
    assert golden.is_model_label(golden.GS_K_LABELER) is False
    assert golden.is_model_label("operator") is False
    assert golden.is_model_label("judge:gpt-6-luna@rel-v1") is True
    assert report_banner([golden.GS_K_LABELER] * 3) is None  # no banner from construction labels alone
    line = report_banner([golden.GS_K_LABELER, "judge:gpt-6-luna@rel-v1"])
    assert line is not None and golden.GS_K_LABELER not in line and "judge:gpt-6-luna@rel-v1 (1)" in line


@pytest.mark.parametrize(
    "labeler",
    [
        "operator",
        "judge:gpt-6-luna@rel-v1",
        "reference:claude-opus-5.5-xhigh@ref-v1",
        "consensus:gpt-6.2-astra+gpt-6.2-sol",
    ],
)
def test_a_gs_k_item_labelled_by_the_operator_or_a_model_is_refused(labeler: str) -> None:
    gs_k = _as_set(_load("valid_gs_t"), "GS-K")
    gs_k.items[0]["labeler"] = labeler
    if labeler == "operator":
        gs_k.items[0]["settlement"] = "settled by the operator"
    problems = validate_golden_file(gs_k)
    assert any("exactly construction:anchor-syndication-group" in p.message for p in problems), problems
    message = next(p.message for p in problems if "exactly construction" in p.message)
    # the six kinds: Q-113 adds model-settlement:claude-opus-5.5-xhigh@<prompt> (settlement only, never operator)
    for kind in ("judge:", "reference:", "consensus:", "operator", "model-settlement:", "construction:<rule>"):
        assert kind in message


def test_a_construction_label_carries_no_settlement_and_labels_only_its_own_set() -> None:
    gs_k = _as_set(_load("valid_gs_t"), "GS-K")
    gs_k.items[0]["settlement"] = "settled"
    assert any("only an operator label" in p.message for p in validate_golden_file(gs_k))
    gs_t = _load("valid_gs_t")
    items = copy.deepcopy(gs_t.items)
    items[0]["labeler"] = golden.GS_K_LABELER
    assert any("labels GS-K items only" in p.message for p in validate_golden_file(GoldenFile(gs_t.header, items)))
    unknown = _as_set(_load("valid_gs_t"), "GS-K")
    unknown.items[0]["labeler"] = "construction:headline-match"
    assert any(p.message.startswith("labeler:") for p in validate_golden_file(unknown))


def test_a_construction_only_file_carries_no_banner() -> None:
    gs_k = _as_set(_load("valid_gs_t"), "GS-K")
    assert validate_golden_file(gs_k) == []
    bannered = GoldenFile({**gs_k.header, "banner": BANNER}, gs_k.items)
    assert _rules(validate_golden_file(bannered)) == {"banner"}


def test_a_construction_label_maps_to_a_synthetic_golden_example_and_back() -> None:
    gs_k = _as_set(_load("valid_gs_t"), "GS-K")
    for item in gs_k.items:
        example = golden_example.to_golden_example(item, gs_k)
        assert golden_example.golden_example_problems(example) == []
        provenance = example["provenance"]
        assert provenance["labeling_method"] == "synthetic" and provenance["annotator_id"] == "SYNTHETIC_SEED"
        assert provenance["model_id"] is None and provenance["model_version"] is None  # no human, no model invented
        assert example["adjudication"]["status"] == "single"
        assert example["label"]["labeler"] == golden.GS_K_LABELER  # the rule, carried losslessly
        assert golden_example.from_golden_example(example)[0] == item


def _gs_k_400() -> GoldenFile:
    """A GS-K-shaped file of §10.7's 400 items (synthetic: 40 outlets in three scope classes, 21 S1 days, both
    modes; test items on outlets no dev item uses). D-M1.9-2's "GS-K's 400 items validate under it", on a fixture; the
    real set is M1.9 pass 2's."""
    scopes = ("local", "state", "national")
    items = []
    for n in range(400):
        outlet_n = n % 40
        split = "test" if outlet_n >= 32 else "dev"
        outlet = f"outlet-{outlet_n:02d}.example"
        day = 1 + n % 21
        items.append({
            "item_id": f"gsk-{n:03d}", "set": "GS-K", "as_of": f"2026-09-{day:02d}",
            "anchors": [f"{outlet}/2026/09/{day:02d}/story-{n}"], "anchor_outlet": outlet,
            "anchor_scope": scopes[outlet_n % 3], "anchor_date": f"2026-09-{day:02d}",
            "tags": ["local" if outlet_n % 3 == 0 else "broad"], "split": split, "labeler": golden.GS_K_LABELER,
            "provisional": False, "labels": {"mode": golden.KNOWN_ITEM_MODES[n % 2]},
            "labelled_at": "2026-09-25T12:00:00Z",
        })  # fmt: skip
    header = {"kind": "header", "schema": golden.SCHEMA, "set": "GS-K", "version": 1, "snapshot": "S1-fixture",
              "manifest_sha256": "0" * 63 + "1", "s1_first_day": "2026-09-01", "stage": "draft"}  # fmt: skip
    return GoldenFile(header, items)


def test_a_400_item_gs_k_shaped_file_validates_under_the_construction_kind() -> None:
    gs_k = _gs_k_400()
    assert len(gs_k.items) == golden.SIZES["GS-K"] == 400
    assert validate_golden_file(gs_k) == []
    as_operator = copy.deepcopy(gs_k)
    for item in as_operator.items:
        item["labeler"], item["settlement"] = "operator", "settled by the operator"
    assert len([p for p in validate_golden_file(as_operator) if "exactly construction" in p.message]) == 400


# ---- Q-113 (v1.11; ADR-090): the model-settlement labeler kind (M4c.10d; REQ-D3-04 as amended, REQ-F3-08) -----------


def test_a_model_settlement_parses_with_the_reference_model_only_and_is_a_model_label() -> None:
    from es_eval.labels import MODEL_SETTLER

    assert MODEL_SETTLER == "model-settlement:claude-opus-5.5-xhigh@settle-model-1"
    assert parse_labeler(MODEL_SETTLER) == ("model-settlement", {"model": "claude-opus-5.5-xhigh",
                                                                  "prompt": "settle-model-1"})  # fmt: skip
    for other in ("model-settlement:gpt-6.2-sol@settle-model-1", "model-settlement:claude-opus-5.5-high@p",
                  "model-settlement:claude-opus-5.5-xhigh", "model-settlement:operator@p"):  # fmt: skip
        assert parse_labeler(other) is None, other
    assert golden.is_model_label(MODEL_SETTLER) is True
    line = report_banner([MODEL_SETTLER, MODEL_SETTLER, "operator"])
    assert line == f"{BANNER}. Labelers and versions: {MODEL_SETTLER} (2)"


def test_a_model_settlement_maps_to_a_models_provenance_never_the_operators() -> None:
    source = _load("valid_gs_t")
    item = next(i for i in source.items if i["labeler"] == "operator")
    settled = {k: v for k, v in item.items() if k != "settlement"} | {
        "labeler": "model-settlement:claude-opus-5.5-xhigh@settle-model-1"
    }
    assert validate_golden_file(GoldenFile(source.header, [settled if i is item else i for i in source.items])) == []
    example = golden_example.to_golden_example(settled, source)
    assert example["provenance"] | {"timestamp": None} == {
        "annotator_id": None, "model_id": "claude-opus-5.5-xhigh", "model_version": "settle-model-1",
        "labeling_method": "llm_only", "calibration_batch_id": None, "timestamp": None,
    }  # fmt: skip
    assert example["adjudication"] == {
        "status": "double_disagree_adjudicated", "adjudicator_id": settled["labeler"],
        "rationale_text": golden_example.MODEL_RATIONALE,
    }  # fmt: skip
    assert golden_example.golden_example_problems(example) == []
    assert "operator" not in json.dumps([example["provenance"], example["adjudication"]])
    back, _header = golden_example.from_golden_example(example)
    assert back == settled
