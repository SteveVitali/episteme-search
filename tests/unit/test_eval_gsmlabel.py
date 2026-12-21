"""``es-eval answers gsm-label`` (``es_eval.gsmlabel``; M3.9, §10.9's similar-documents row): the seed's judge item, the
headline-lexical variant's top 10 without the seed's own group, and the grades file read back by seed. Synthetic text
only (I-6); the Luna session itself is M3.9's run and is not exercised here."""

from __future__ import annotations

import json
from pathlib import Path

from es_eval import gsm, gsmlabel


def test_the_seed_s_headline_and_description_are_the_query() -> None:
    item = gsmlabel.seed_item("a.example/1", "Harbor ferry resumes", "Service returns on Monday")
    assert item["item_id"] == "a.example/1" and item["tags"] == []
    assert item["text"] == "Articles like this one: Harbor ferry resumes (Service returns on Monday)"
    assert gsmlabel.seed_item("a.example/1", "Harbor ferry resumes", None)["text"].endswith("resumes")


def test_the_variant_leaves_out_the_seed_s_group_and_keeps_ten() -> None:
    found = {"s": ["s", "twin", *[f"d{i}" for i in range(12)]], "t": ["x"]}
    lists = gsmlabel.variant_lists(found, {"s": ["s", "twin"]})
    assert lists == {"s": [f"d{i}" for i in range(gsm.TOP)], "t": ["x"]} and gsm.TOP == 10


def test_the_grades_file_is_read_back_by_seed(tmp_path: Path) -> None:
    path = tmp_path / "gsm-grades.jsonl"
    assert gsmlabel.gsm_grades(path) == {}
    rows = [{"query_id": "s", "url_key": "d1", "grade": 3}, {"query_id": "s", "url_key": "d2", "grade": 0},
            {"query_id": "t", "url_key": "d1", "grade": 2}]  # fmt: skip
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n\n", encoding="utf-8")
    assert gsmlabel.gsm_grades(path) == {"s": {"d1": 3, "d2": 0}, "t": {"d1": 2}}
