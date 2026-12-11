"""Evaluation's isolation and text bound (spec Part 10 §10.6, §10.15; Part 11 §11.3, §11.4.4; REQ-D3-02, REQ-D3-08,
REQ-D3-26, REQ-F3-17). Tier 1: no network.

The two lint rows (``eval-text``, ``eval-keys``) run in the ``test`` job through ``make lint-harness``; here each is
shown clean on the repository and failing on a planted violation. The import row (``openai`` only under ``eval/``,
Google's SDK nowhere, Q-104) is ``tests/unit/test_lint_harness.py::test_eval_vendor_row``; the image half is
``tests/images/test_app_image.py``.
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from es_eval import cli, keys, store

from es.clock import FakeClock
from es.ops.copy_cache import CacheInsideRepositoryError, CopyExpiredError
from tests.lint import harness
from tests.lint.evaluation import check_eval_keys, check_eval_text, is_prose

ROOT = Path(__file__).resolve().parents[2]
FETCHED = datetime(2026, 9, 1, 8, 0, tzinfo=UTC)


def _plant(root: Path, rel: str, content: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8", errors="surrogateescape"))  # "\udcff" plants the byte 0xff


# ---- the skeleton of §10.6 "Where things live" ---------------------------------------------------------------------


def test_the_evaluation_tree_of_section_10_6_exists() -> None:
    for rel in ("eval/golden", "eval/manifests", "eval/fixtures/ci", "eval/reports"):
        assert (ROOT / rel).is_dir(), rel
    for rel in ("eval/ledger.jsonl", "eval/vendor_passes.toml", "eval/es_eval/__main__.py"):
        assert (ROOT / rel).is_file(), rel
    assert {r.id for r in harness.RULES} >= {"eval-text", "eval-keys"}


def test_nothing_under_eval_calls_a_vendor_at_m0() -> None:
    """The evaluation SDKs may be imported under eval/ (§10.15), but no module does yet: the clients are M1.8a's."""
    for path in sorted((ROOT / "eval").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            assert not [n for n in names if re.match(r"(openai|anthropic|voyageai|google)(\.|$)", n)], path


# ---- AC 3: the text bound -----------------------------------------------------------------------------------------


def test_the_scan_finds_no_article_text_under_eval() -> None:
    assert check_eval_text(ROOT) == []


@pytest.mark.parametrize(
    ("rel", "content", "message"),
    [
        ("eval/reports/r1.md", 'Results\n\n<p class="lede">The council voted.</p>\n', "HTML markup"),
        ("eval/fixtures/ci/page.html", "<html></html>", "HTML or XML file"),
        ("eval/manifests/s1.jsonl", '{"url_key": "a.example/x", "headline": "Council votes"}\n', "article text"),
        ("eval/manifests/s1.csv", "url_key,title\na.example/x,Council votes\n", "article text"),
        ("eval/vendor_passes.toml", '[x]\nbody = "words"\n', "article text"),
        (
            "eval/fixtures/ci/outputs.jsonl",
            '{"output": "' + " ".join(["The harbor council voted on Tuesday to approve the schedule."] * 3) + '"}\n',
            "prose",
        ),
        ("eval/fixtures/ci/article.txt", "The harbor council voted on Tuesday.\n", "cannot read"),
        ("eval/fixtures/ci/rec.json.gz", "x", "cannot read"),
        ("eval/manifests/s1.json", "\udcff", "binary"),
        ("eval/golden/gs_t.jsonl", '{"text": "ferry", "labels": {"body": "words"}}\n', "article text"),
        ("eval/golden/gs_t.jsonl", '{"text": "ferry", "labels": {"why": "<div class=\\"x\\">"}}\n', "HTML markup"),
    ],
)
def test_the_scan_fails_on_planted_article_text(tmp_path: Path, rel: str, content: str, message: str) -> None:
    _plant(tmp_path, rel, content)
    found = check_eval_text(tmp_path)
    assert [v.rule for v in found] == ["eval-text"] and message in found[0].message, found


def test_an_npz_recording_holds_only_keys_kinds_and_float16_vectors(tmp_path: Path) -> None:
    import numpy as np

    target = tmp_path / "eval" / "fixtures" / "ci"
    target.mkdir(parents=True)
    np.savez(target / "vectors.npz", keys=np.asarray(["a" * 64]), kinds=np.asarray(["document"]),
             vectors=np.zeros((1, 4), dtype=np.float16))  # fmt: skip
    assert check_eval_text(tmp_path) == []
    words = ["the", "harbor", "council", "voted", "on", "tuesday"]
    bad = {
        "text": {"keys": np.asarray(["The harbor council voted on Tuesday"])},
        "objects": {"keys": np.asarray(["a" * 64]), "kinds": np.asarray(["document"]),
                    "vectors": np.asarray([{"body": "words"}], dtype=object)},
        "bytes": {"keys": np.asarray(["a" * 64]), "kinds": np.asarray(["document"]),
                  "vectors": np.frombuffer(b"The harbor council", dtype=np.uint8).reshape(1, -1)},
        "words": {"keys": np.asarray(["a" * 64] * 6), "kinds": np.asarray(words),
                  "vectors": np.zeros((6, 4), dtype=np.float16)},
        "extra": {"keys": np.asarray(["a" * 64]), "kinds": np.asarray(["query"]),
                  "vectors": np.zeros((1, 4), dtype=np.float16), "notes": np.arange(3)},
    }  # fmt: skip
    for name, arrays in bad.items():
        np.savez(target / f"{name}.npz", **arrays)  # type: ignore[arg-type]
    (target / "fake.npz").write_bytes(b"not a zip at all")
    found = dict(sorted((v.path.rsplit("/", 1)[1], v.message) for v in check_eval_text(tmp_path)))
    assert sorted(found) == sorted([f"{n}.npz" for n in bad] + ["fake.npz"])
    assert "pickles" in found["objects.npz"] and "pickles" in found["fake.npz"]
    assert "float16" in found["bytes.npz"] and "kinds" in found["words.npz"] and "members" in found["extra.npz"]


def test_authored_query_files_and_placeholders_are_not_article_text(tmp_path: Path) -> None:
    query = " ".join(["what did the harbor council decide about the winter ferry schedule"] * 3)
    _plant(tmp_path, "eval/golden/gs_t.jsonl", '{"text": "' + query + '"}\n')
    _plant(tmp_path, "eval/golden/mapping.toml", 'rule = "consensus:<a>+<b> and judge:<m>@<p>"\n')
    _plant(tmp_path, "eval/reports/r1.md", "nDCG@10 0.61 (n = 96); " + "plain words " * 40 + "\n")
    _plant(tmp_path, "eval/results/gate.json", '{"notes": "{\\"a\\": 1, \\"b\\": [1, 2, 3]}"}')
    assert check_eval_text(tmp_path) == []


def test_prose_is_a_long_run_of_plain_words() -> None:
    assert is_prose(" ".join(["Residents of the north shore had asked for crossings."] * 3))
    assert not is_prose("a short sentence of plain words.")
    assert not is_prose(" ".join(["0.61", "n=96", "nDCG@10", "x.example/a"] * 10))


def _store(tmp_path: Path, clock: FakeClock) -> Path:
    directory = tmp_path / "eval-text"
    texts = store.text_store(directory, clock)
    texts.put("s1-0001", b"materialized article text")
    clock.advance(timedelta(days=50))
    texts.put("s1-0002", b"a later copy")
    return directory


def test_a_copy_past_97_days_is_refused_then_purged(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeClock(FETCHED)
    directory = _store(tmp_path, clock)
    texts = store.text_store(directory, clock)
    clock.travel_to(FETCHED + timedelta(days=97) - timedelta(seconds=1))
    assert texts.get("s1-0001") == b"materialized article text"  # 96 days 23:59:59 old: readable
    clock.travel_to(FETCHED + timedelta(days=97))
    with pytest.raises(CopyExpiredError):
        texts.get("s1-0001")
    assert cli.main(["cache", "purge", "--dir", str(directory)], clock=clock) == 0
    assert "purged 1 copy(ies)" in capsys.readouterr().out
    assert texts.keys() == ["s1-0002"]  # 47 days old: kept
    with pytest.raises(KeyError):
        texts.get("s1-0001")


def test_the_store_lists_copies_and_never_lives_in_the_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = FakeClock(FETCHED)
    directory = _store(tmp_path, clock)
    clock.advance(timedelta(days=50))
    assert cli.main(["cache", "list", "--dir", str(directory)], clock=clock) == 0
    listed = capsys.readouterr().out.splitlines()
    assert [line.split("\t")[::2] for line in listed] == [["s1-0001", "expired"], ["s1-0002", "readable"]]
    with pytest.raises(CacheInsideRepositoryError):
        store.text_store(ROOT / "eval" / "cache", clock)


# ---- AC 4: no judge or labeler key in workflows, Compose or IaC ---------------------------------------------------


def test_the_key_grep_finds_nothing_in_the_repository() -> None:
    assert check_eval_keys(ROOT) == []


@pytest.mark.parametrize(
    ("rel", "content"),
    [
        (".github/workflows/eval.yml", "env:\n  ES_EVAL_OPENAI_API_KEY: ${{ secrets.X }}\n"),
        (".github/workflows/ci.yml", "    run: OPENAI_API_KEY=$K make eval\n"),
        ("compose.yaml", "services:\n  worker:\n    environment:\n      GEMINI_API_KEY: x\n"),
        (".github/workflows/eval-replay.yml", "env:\n  GEMINI_API_KEY: ${{ secrets.G }}\n"),  # refused after Q-104 too
        ("compose.prod.yaml", "x: ANTHROPIC_API_KEY\n"),
        ("ops/infra/__main__.py", 'secret = "sk-proj-' + "a" * 24 + '"\n'),
        ("ops/infra/stack.yaml", "key: AIza" + "B" * 35 + "\n"),
    ],
)
def test_the_key_grep_fails_on_a_planted_key(tmp_path: Path, rel: str, content: str) -> None:
    _plant(tmp_path, rel, content)
    found = check_eval_keys(tmp_path)
    assert [(v.rule, v.path) for v in found] == [("eval-keys", rel)], found
    assert "a" * 24 not in found[0].message  # a value is never echoed whole


def test_the_key_grep_reads_ops_infra_once_it_exists_and_nothing_else(tmp_path: Path) -> None:
    _plant(tmp_path, "docs/notes.md", "OPENAI_API_KEY is set in the operator's local file\n")
    _plant(tmp_path, "eval/README.md", "ES_EVAL_OPENAI_API_KEY\n")  # the evaluation's own names live here
    assert check_eval_keys(tmp_path) == []


# ---- AC 6: evaluation never uses the product key ------------------------------------------------------------------

# The product's Anthropic and Voyage keys (Part 09 §9.8) and where they are mounted, and the variables the vendor
# SDKs read by default, which would hand evaluation a key that is not its own.
PRODUCT_KEY_NAMES = ("es-anthropic", "es-voyage", "/run/es/secrets")
SDK_DEFAULT_NAMES = ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "VOYAGE_API_KEY")


def test_evaluation_key_names_are_its_own() -> None:
    names = set(keys.EVAL_KEY_NAMES.values())
    assert all(name.startswith("ES_EVAL_") for name in names)
    assert not names & {*PRODUCT_KEY_NAMES, *SDK_DEFAULT_NAMES}
    assert set(keys.EVAL_KEY_NAMES) == {"openai", "anthropic", "voyage"}  # Google is not called (Q-104)


def test_google_has_no_evaluation_key() -> None:
    """M1.8c AC-5: Google is not called (Q-104), so asking for its key raises even when a Gemini name is set."""
    with pytest.raises(keys.MissingEvaluationKeyError, match="no evaluation key is defined"):
        keys.eval_key("google", {"ES_EVAL_GEMINI_API_KEY": "k", "GEMINI_API_KEY": "k"})
    assert not [n for n in (*keys.__all__, *keys.EVAL_KEY_NAMES.values()) if "GEMINI" in n.upper()]


def test_nothing_under_eval_names_or_reads_the_product_key() -> None:
    for path in sorted((ROOT / "eval").rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT).as_posix()
        for name in (*PRODUCT_KEY_NAMES, *SDK_DEFAULT_NAMES):
            assert not re.search(rf"(?<![A-Z_]){re.escape(name)}(?![A-Za-z0-9_-])", text), (rel, name)
        if path.suffix == ".py":
            tree = ast.parse(text)
            for node in ast.walk(tree):  # evaluation reads no variable itself; the caller hands eval_key a mapping
                assert not (isinstance(node, ast.Attribute) and node.attr in {"environ", "getenv"}), rel
                assert not (isinstance(node, ast.Name) and node.id in {"environ", "getenv"}), rel
                assert not (
                    isinstance(node, ast.ImportFrom) and {a.name for a in node.names} & {"environ", "getenv"}
                ), rel


def test_eval_key_reads_only_the_evaluation_name() -> None:
    product_only = {"ANTHROPIC_API_KEY": "x", "OPENAI_API_KEY": "y", "es-anthropic": "z"}
    for vendor in keys.EVAL_KEY_NAMES:
        with pytest.raises(keys.MissingEvaluationKeyError):
            keys.eval_key(vendor, product_only)
    assert keys.eval_key("openai", {"ES_EVAL_OPENAI_API_KEY": "k-eval", "OPENAI_API_KEY": "k-other"}) == "k-eval"
    with pytest.raises(keys.MissingEvaluationKeyError, match="no evaluation key"):
        keys.eval_key("xai", {})


# ---- the es-eval entry --------------------------------------------------------------------------------------------


def test_es_eval_validates_golden_files(capsys: pytest.CaptureFixture[str]) -> None:
    fixtures = ROOT / "tests" / "fixtures" / "golden"
    assert cli.main(["validate", str(fixtures / "valid_gs_t.jsonl")]) == 0
    assert cli.main(["validate", str(fixtures / "outlet_overlap.jsonl")]) == 1
    assert "[outlet-holdout]" in capsys.readouterr().out
    assert cli.main(["validate"]) == 0  # the committed eval/golden/
    assert cli.main(["spend"]) == 0
    assert "cut order: C, B, 12, reserve" in capsys.readouterr().out
