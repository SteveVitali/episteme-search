"""M1.9 deliverable 11's CI slice and recordings (spec Part 10 §10.12 "Slice", "Recordings"; §10.7 "GS-T styles",
"Tag minimums", "Splits"; D-M1.9-9; ADR-037): the seeded selection, the document roles and the 1,800 limit, GS-K's
rare-keyword positions, and the float16 vectors under the strict-replay keys FakeVoyage reads. Tier 1: no network."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from es_eval import gaterun, recordings
from es_eval.variants import embed_key

from es.ingest.texts import DocumentText, embedding_input
from es.ingest.tokenizer import voyage_tokenizer
from tests.fakes.voyage import FakeVoyage, replay_key

STYLES = ("style:keyword", "style:entity", "style:question", "style:agent")


def _gs_t(n: int = 96) -> list[dict[str, Any]]:
    cats = recordings.CATEGORY_TAGS
    return [{"item_id": f"t{i:03d}", "split": "test" if (i // 4) % 4 == 0 else "dev",
             "tags": [STYLES[i % 4], cats[i % len(cats)]] + (["broad"] if i == 7 else [])}
            for i in range(n)] + [{"item_id": "r1", "split": "reserve", "tags": ["style:keyword"]}]  # fmt: skip


def test_gs_t_follows_the_style_shares_the_splits_and_the_category_floors_and_never_the_reserve() -> None:
    items = _gs_t()
    chosen = recordings.select_gs_t(items, seed=3)
    by_id = {i["item_id"]: i for i in items}
    assert len(chosen) == 20 and "r1" not in chosen
    assert recordings.style_quotas() == {"style:keyword": 6, "style:entity": 6, "style:question": 5, "style:agent": 3}
    styles = Counter(t for q in chosen for t in by_id[q]["tags"] if t.startswith("style:"))
    assert styles == Counter(recordings.style_quotas())
    assert Counter(by_id[q]["split"] for q in chosen) == {"dev": 15, "test": 5}  # 72:24 of 20
    for cat in recordings.CATEGORY_TAGS:
        assert sum(cat in by_id[q]["tags"] for q in chosen) >= recordings.CATEGORY_FLOOR
    assert recordings.select_gs_t(items, seed=3) == chosen  # seeded
    assert recordings.select_gs_t(items, seed=4) != chosen


def test_gs_k_takes_half_each_mode_in_split_proportion() -> None:
    items: list[dict[str, Any]] = [{"item_id": f"k{i:03d}", "split": ("dev", "test", "dev", "dev", "reserve")[i % 5],
              "labels": {"mode": "headline" if i % 2 else "rare-keywords"}} for i in range(400)]  # fmt: skip
    chosen = recordings.select_gs_k(items, seed=1)
    by_id = {i["item_id"]: i for i in items}
    assert len(chosen) == 100 and not any(by_id[q]["split"] == "reserve" for q in chosen)
    assert Counter(by_id[q]["labels"]["mode"] for q in chosen) == {"headline": 50, "rare-keywords": 50}
    for mode in ("headline", "rare-keywords"):  # each mode's 50 in its own dev:test proportion (3:1 here)
        splits = Counter(by_id[q]["split"] for q in chosen if by_id[q]["labels"]["mode"] == mode)
        assert abs(splits["dev"] - 37.5) <= 1 and splits["dev"] + splits["test"] == 50


def test_slice_documents_keep_first_roles_draw_distractors_and_refuse_past_the_limit() -> None:
    pools = {"t1": {"judge": ["a", "b"], "copies": {"c": "a"}, "denied": ["d"], "unreadable": ["e"]},
             "t2": {"judge": ["b", "f"], "copies": {}, "denied": [], "unreadable": []}}  # fmt: skip
    gs_k = [{"item_id": "k1", "anchors": ["a"]}, {"item_id": "k2", "anchors": ["g"]}]
    docs = recordings.slice_documents(gs_t=["t1", "t2"], pools=pools, gs_k=gs_k, canonical_of={"g": "h"},
                                      candidates=[f"x{i}" for i in range(50)] + ["a", "h"], seed=7,
                                      distractors=10)  # fmt: skip
    assert docs["pool"] == ["a", "b", "c", "d", "e", "f"]  # judged, copies, denied and unreadable members
    assert docs["known_item"] == ["g", "h"]  # "a" is already a pool member; the anchor's canonical joins
    assert len(docs["distractor"]) == 10 and not set(docs["distractor"]) & {"a", "h"}
    again = recordings.slice_documents(gs_t=["t1", "t2"], pools=pools, gs_k=gs_k, canonical_of={"g": "h"},
                                       candidates=[f"x{i}" for i in range(50)], seed=7, distractors=10)  # fmt: skip
    assert again["distractor"] == docs["distractor"]  # seeded
    with pytest.raises(ValueError, match="past"):
        recordings.slice_documents(gs_t=["t1"], pools=pools, gs_k=[], canonical_of={}, candidates=list("xyzuvw"),
                                   seed=7, distractors=10, limit=8)  # fmt: skip


def test_rare_keyword_positions_rebuild_the_same_query_from_a_whitespace_split() -> None:
    title = "The Mayor's zoning -plan for Zoning Burley,"
    tokens = [(1, "The", None), (2, "Mayor's", "mayor"), (3, "zoning", "zone"), (4, "-plan", "plan"),
              (5, "for", None), (6, "Zoning", "zone"), (7, "Burley,", "burley")]  # fmt: skip
    ndoc = {"mayor": 900, "zone": 40, "plan": 300, "burley": 2}
    positions = gaterun.rare_keyword_positions(tokens, ndoc)
    assert positions == [3, 4, 7]
    assert gaterun.keywords_at(recordings._split_words(title), positions) == gaterun.rare_keywords(tokens, ndoc)
    assert gaterun.rare_keywords(tokens, ndoc) == "zoning plan Burley"


def test_vectors_round_trip_as_float16_under_the_replay_keys_fakevoyage_reads(tmp_path: Path) -> None:
    tokenizer = voyage_tokenizer()
    stored = "[" + ",".join(["0.5", "-0.25"] * 512) + "]"  # a halfvec(1024)'s text form
    rows = [("u1", "Headline", "Teaser", "fulltext", "Body words here.", stored, 0),
            ("u2", "Wire head", "Wire teaser", "teaser_only", None, stored, 0)]  # fmt: skip
    inputs = recordings.document_inputs(rows, tokenizer)
    text, vector, tokens, reported = inputs["u1"]
    assert text == embedding_input(DocumentText("Headline", "Teaser", "Body words here.", False), tokenizer).text
    assert vector.dtype == np.float16 and vector.shape == (1024,) and (tokens, reported) == (tokens, 0)
    assert inputs["u2"][0] == "Wire head\n\nWire teaser"  # teaser-only: headline and teaser, never a body
    key = embed_key("voyage-4-lite", 1024, "document", text)
    assert key == replay_key("voyage-4-lite", 1024, "document", text)
    path = tmp_path / "vectors.npz"
    sha = recordings.write_vectors(path, {key: vector, "q": np.ones(1024)}, {key: "document", "q": "query"})
    assert len(sha) == 64
    recorded = recordings.read_vectors(path)
    fake = FakeVoyage(mode="replay", recordings=recorded)
    result = fake.embed([text], model="voyage-4-lite", input_type="document", output_dimension=1024,
                        output_dtype="float")  # fmt: skip
    assert result.vectors[0][:2] == (0.5, -0.25)
    with np.load(path) as data:
        assert data["vectors"].dtype == np.float16 and list(data["kinds"]) == sorted(["document", "query"])


def test_halfvec_text_parses_to_float16() -> None:
    parsed = recordings.halfvec("[0.1,-2,3.5]")
    assert parsed.dtype == np.float16 and parsed.tolist() == pytest.approx([0.1, -2.0, 3.5], abs=1e-3)


def test_the_vectors_file_is_byte_stable_and_the_replay_only_client_refuses_a_miss(tmp_path: Path) -> None:
    vectors = {"b": np.full(1024, 0.5), "a": np.full(1024, -1.0)}
    kinds = {"a": "document", "b": "query"}
    first = recordings.write_vectors(tmp_path / "one.npz", vectors, kinds)
    second = recordings.write_vectors(tmp_path / "two.npz", dict(reversed(vectors.items())), kinds)
    assert first == second  # sorted keys and fixed member times: a re-run leaves the committed file unchanged
    text = "a query"
    key = embed_key("voyage-4-lite", 1024, "query", text)
    replay = recordings.ReplayOnly({key: (0.1,) * 1024}, {})
    got = replay.embed([text], model="voyage-4-lite", input_type="query", output_dimension=1024, output_dtype="float")
    assert got.vectors[0][0] == 0.1 and got.total_tokens == 0
    with pytest.raises(KeyError, match="unrecorded-call"):
        replay.embed(["another"], model="voyage-4-lite", input_type="query", output_dimension=1024,
                     output_dtype="float")  # fmt: skip
    with pytest.raises(KeyError, match="unrecorded-call"):
        replay.rerank(text, ["a document"], model="rerank-3-lite")


def test_the_committed_recordings_cover_the_slice_and_hold_no_text() -> None:
    """The recordings M1.10 replays (D-M1.9-9): every slice document's input has a float16 vector, the slice holds
    dev and test items only, at most 1,800 documents, and the files carry keys and numbers, never text."""
    import json

    sliced = json.loads(recordings.SLICE.read_text(encoding="utf-8"))
    assert len(sliced["gs_t"]) == 20 and len(sliced["gs_k"]) == 100
    assert {r["split"] for r in sliced["gs_t"] + sliced["gs_k"]} <= {"dev", "test"}
    assert sliced["counts"]["total"] <= recordings.MAX_DOCUMENTS and not sliced["not_embedded"]
    assert all((r["query_words"] is None) == (r["mode"] == "headline") for r in sliced["gs_k"])
    with np.load(recordings.VECTORS) as data:
        assert data["vectors"].dtype == np.float16 and data["vectors"].shape[1] == 1024
        assert all(len(str(k)) == 64 for k in data["keys"])  # sha256 keys, no text
    scores = json.loads(recordings.RERANK.read_text(encoding="utf-8"))["scores"]
    assert scores and all(len(k) == 64 and isinstance(v, float) for k, v in scores.items())


def test_document_coverage_finds_a_slice_document_without_its_recorded_vector() -> None:
    from es.vendors.voyage import DIMENSION, MODEL

    stored = np.asarray([0.5, -0.25], dtype=np.float16)
    docs = {"a.example/x": ("input x", stored, 3, 3), "a.example/y": ("input y", stored, 3, 3),
            "a.example/copy": ("input x", stored, 3, 3)}  # fmt: skip
    keys = {t: embed_key(MODEL, DIMENSION, "document", t) for t in ("input x", "input y")}
    full = {keys["input x"]: (0.5, -0.25), keys["input y"]: (0.5, -0.25)}
    assert recordings.document_coverage(docs, full)["covered"]
    gap = recordings.document_coverage(docs, {keys["input x"]: (0.5, -0.25)})
    assert gap["missing"] == ["a.example/y"] and not gap["covered"]
    off = recordings.document_coverage(docs, {**full, keys["input y"]: (0.5, 0.25)})
    assert off["differ"] == ["a.example/y"] and off["missing"] == [] and not off["covered"]
    twin = {**docs, "a.example/copy": ("input x", np.asarray([0.5, -0.2499], dtype=np.float16), 3, 3)}
    near = recordings.document_coverage(twin, full)  # a syndicated copy embedded apart: its sibling's vector serves
    assert near["covered"] and near["twins"] == 1 and near["twins_min_cosine"] >= recordings.CHECK_COSINE
