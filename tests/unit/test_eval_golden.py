"""Golden files, the tier-1 validator, the banner and the ``GoldenExample`` mapping (spec Part 10 §10.7, §10.12 tier 1;
REQ-D3-04, REQ-D3-05, REQ-F3-08). No network."""

from __future__ import annotations

import copy
import json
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
        if set_name == "GS-U":
            item["anchor_date"] = "2026-09-25"  # S1 day 25: the week after the snapshot
        items.append(item)
    return GoldenFile(header, items)


# ---- AC 1: the schema, the labeler vocabulary, the banner ---------------------------------------------------------


@pytest.mark.parametrize(
    ("labeler", "kind"),
    [
        ("judge:gpt-6-luna@rel-v1", "judge"),
        ("judge:gpt-6.1-terra@faith-v2", "judge"),
        ("reference:claude-opus-5.5-xhigh@ref-v1", "reference"),
        ("consensus:gemini-4-carbon+gpt-6.2-sol", "consensus"),
        ("consensus:gemini-4-carbon@lab-v1+gpt-6.2-sol@lab-v1", "consensus"),
        ("operator", "operator"),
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
                    "consensus:gemini-4-carbon+gpt-6.2-sol (1)"):  # fmt: skip
        assert labeler in line
    assert "operator" not in line
    assert report_banner(["operator", "operator"]) is None


def test_a_header_is_checked() -> None:
    valid = _load("valid_gs_t")
    for change in ({"schema": "es-golden/2"}, {"stage": "final"}, {"manifest_sha256": "abc"}, {"version": 0}):
        assert _rules(validate_golden_file(GoldenFile({**valid.header, **change}, valid.items))) == {"schema"}


# ---- frozen sets: tag minimums and a held-out outlet per scope class ---------------------------------------------


def _frozen_gs_t(tag_counts: dict[str, int]) -> GoldenFile:
    """A 120-item GS-T (72 dev, 24 test, 24 reserve) whose items carry the tags in ``tag_counts``."""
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
                tags=[tag for tag, k in tag_counts.items() if n <= k],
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


def test_the_mapping_file_names_the_type_read_at_the_h21_pin() -> None:
    mapping = golden_example.read_mapping()
    readout = (ROOT / "docs" / "build" / "readouts" / "HUMAN-H21.md").read_text(encoding="utf-8")
    assert mapping["source"]["commit"] in readout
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
