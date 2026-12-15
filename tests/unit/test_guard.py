"""The shared guard normalizer, G1 to G12 and the second implementation (spec Part 10 §10.11, Part 02 §2.2; REQ-D3-20).

Tier 1 (§10.12): no network. The product function (``es.guard``) and evaluation's independent implementation
(``es_eval.guard_check``) give §10.11's verdict on every fixture and agree on generated text; dropping or reordering a
step of the transform changes at least one fixture's verdict.
"""

from __future__ import annotations

import ast
import functools
import json
from collections.abc import Callable, Sequence
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from es_eval import guard_check
from hypothesis import given, settings
from hypothesis import strategies as st

from es.guard import (
    GATE_RULES_VERSION,
    NORMALIZER_VERSION,
    K,
    PackDocument,
    grams,
    guard_version_string,
    normalize,
    verbatim,
    violates,
    violates_ask_unit,
    violates_summary,
    words,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "guard" / "g1_g12.json"
Verdict = str  # "serve" | "drop"


@cache
def _fixtures() -> dict[str, Any]:
    return json.loads(FIXTURES.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _pack(names: Sequence[str]) -> list[PackDocument]:
    documents = _fixtures()["documents"]
    return [PackDocument(**documents[name]) for name in names]


def _eval_pack(names: Sequence[str]) -> list[dict[str, str | None]]:
    documents = _fixtures()["documents"]
    return [dict(documents[name]) for name in names]


def _serve(units: Sequence[str], is_violation: Callable[[str, Sequence[str]], bool]) -> list[Verdict]:
    """Serve units in order: a dropped unit is not served, so it is not part of a later unit's served prefix."""
    served: list[str] = []
    verdicts: list[Verdict] = []
    for unit in units:
        if is_violation(unit, served):
            verdicts.append("drop")
        else:
            verdicts.append("serve")
            served.append(unit)
    return verdicts


def _product_verdicts(check: dict[str, Any], to_words: Callable[[str], list[str]] = words) -> list[Verdict]:
    pack = _pack(check["pack"])
    k = _fixtures()["k"]

    def is_violation(unit: str, served: Sequence[str]) -> bool:
        prior = to_words(" ".join(served))[-(k - 1) :] if served else []
        return verbatim._violates_words([*prior, *to_words(unit)], pack, k, to_words)

    return _serve(check["units"], is_violation)


def _eval_verdicts(check: dict[str, Any]) -> list[Verdict]:
    pack = _eval_pack(check["pack"])
    k = _fixtures()["k"]
    return _serve(check["units"], lambda unit, served: guard_check.check_ask_unit(unit, served, pack, k))


FIXTURE_IDS = [f"G{n}" for n in range(1, 13)]


def _fixture(fixture_id: str) -> dict[str, Any]:
    return next(f for f in _fixtures()["fixtures"] if f["id"] == fixture_id)


def test_the_fixture_file_holds_g1_to_g12_once_each_at_k_10() -> None:
    assert [f["id"] for f in _fixtures()["fixtures"]] == FIXTURE_IDS
    assert _fixtures()["k"] == K == 10


@pytest.mark.parametrize("fixture_id", FIXTURE_IDS)
def test_the_product_guard_gives_the_verdict_of_section_10_11(fixture_id: str) -> None:
    for check in _fixture(fixture_id)["checks"]:
        assert _product_verdicts(check) == check["verdicts"], check["units"]


@pytest.mark.parametrize("fixture_id", FIXTURE_IDS)
def test_the_second_implementation_gives_the_same_verdict(fixture_id: str) -> None:
    for check in _fixture(fixture_id)["checks"]:
        assert _eval_verdicts(check) == check["verdicts"] == _product_verdicts(check), check["units"]


def _ask_unit(unit: str, served: Sequence[str], pack: list[PackDocument]) -> bool:
    return violates_ask_unit(unit, served, pack)


@pytest.mark.parametrize("fixture_id", FIXTURE_IDS)
def test_the_public_ask_unit_function_matches_the_fixture(fixture_id: str) -> None:
    for check in _fixture(fixture_id)["checks"]:
        verdicts = _serve(check["units"], functools.partial(_ask_unit, pack=_pack(check["pack"])))
        assert verdicts == check["verdicts"]


def test_each_fixture_records_its_section_10_11_expectation() -> None:
    expected = {"G2": "serve", "G3": "serve", "G9": "serve", "G12": "the second unit drops"}
    for fixture in _fixtures()["fixtures"]:
        assert fixture["expected"] == expected.get(fixture["id"], "drop")
        final = [check["verdicts"][-1] for check in fixture["checks"]]
        assert set(final) == {"serve" if fixture["expected"] == "serve" else "drop"}


# ---- the transform, step by step --------------------------------------------------------------------------------


def test_the_normalizer_follows_section_10_11_in_order() -> None:
    assert [name for name, _ in verbatim.STEPS] == [
        "nfkc",
        "unescape-html",
        "map-quotes",
        "casefold",
        "remove-apostrophes",
        "punctuation-to-space",
    ]
    assert words("Trump\u2019s") == words("Trump's") == ["trumps"]  # §10.11's own example
    assert words("\u201cState-run\u201d  &amp; \uff21\uff22\uff23\nclinic") == ["state", "run", "abc", "clinic"]
    assert normalize("Hello,   WORLD!") == "hello world"
    assert words("$5 at 9% — ok\u2026") == ["$5", "at", "9", "ok"]  # "$" is a symbol (S) and kept; "%" and dashes are P
    assert words("") == [] and words(" \t\n") == []


def _variant_words(
    drop: str | None = None, swap: tuple[int, int] | None = None, split_on_space: bool = False
) -> Callable[[str], list[str]]:
    steps = [step for name, step in verbatim.STEPS if name != drop]
    if swap:
        steps[swap[0]], steps[swap[1]] = steps[swap[1]], steps[swap[0]]

    def to_words(text: str) -> list[str]:
        for step in steps:
            text = step(text)
        return text.split(" ") if split_on_space else text.split()

    return to_words


def _all_verdicts(to_words: Callable[[str], list[str]]) -> list[list[Verdict]]:
    return [_product_verdicts(check, to_words) for f in _fixtures()["fixtures"] for check in f["checks"]]


VARIANTS: dict[str, dict[str, Any]] = {
    **{f"without {name}": {"drop": name} for name, _ in verbatim.STEPS},
    "whitespace not collapsed": {"split_on_space": True},
}


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_a_change_to_the_normalizer_fails_at_least_one_fixture(variant: str) -> None:
    """REQ-D3-20's verification: each step of the transform is load-bearing for some fixture."""
    baseline = _all_verdicts(words)
    assert baseline == [check["verdicts"] for f in _fixtures()["fixtures"] for check in f["checks"]]
    assert _all_verdicts(_variant_words(**VARIANTS[variant])) != baseline


# Pairs of steps that commute on every input: case-folding neither makes nor takes a quote mark or an apostrophe.
COMMUTING = {("map-quotes", "casefold"), ("casefold", "remove-apostrophes")}
# Inputs on which the order of §10.11's steps shows. NFKC runs before HTML unescaping, as the spec orders them, so an
# entity-encoded fullwidth letter is unescaped after NFKC and stays fullwidth (case-folded).
PROBES = {
    "Trump&rsquo;s": ["trumps"],
    "&#xFF21;BC": ["\uff41bc"],
    "x&apos;s": ["xs"],
    "\uff21'b": ["ab"],
}
NAMES = [name for name, _ in verbatim.STEPS]


@pytest.mark.parametrize(
    "pair",
    [(a, b) for i, a in enumerate(NAMES) for b in NAMES[i + 1 :] if (a, b) not in COMMUTING],
    ids=" <-> ".join,
)
def test_every_order_sensitive_swap_of_two_steps_is_caught(pair: tuple[str, str]) -> None:
    assert {text: words(text) for text in PROBES} == PROBES
    swapped = _variant_words(swap=(NAMES.index(pair[0]), NAMES.index(pair[1])))
    fixture_changed = _all_verdicts(swapped) != _all_verdicts(words)
    assert fixture_changed or any(swapped(text) != expected for text, expected in PROBES.items())


def test_the_entity_encoded_apostrophe_is_caught_by_a_fixture_when_unescaping_moves_after_the_quote_map() -> None:
    swapped = _variant_words(swap=(NAMES.index("unescape-html"), NAMES.index("map-quotes")))
    assert _all_verdicts(swapped) != _all_verdicts(words)


# ---- the set form and its edges -----------------------------------------------------------------------------------


def test_grams_are_the_set_of_k_word_windows() -> None:
    assert grams(["a", "b", "c"], 2) == {("a", "b"), ("b", "c")}
    assert grams(["a", "b"], 3) == frozenset()
    with pytest.raises(ValueError, match="k must be at least 1"):
        grams(["a"], 0)


def test_a_body_and_a_description_are_tested_separately() -> None:
    body = "one two three four five"
    description = "six seven eight nine ten"
    document = PackDocument(title="", body=body, publisher_description=description)
    assert not violates("one two three four five six seven eight nine ten", [document])
    assert (
        guard_check.check_text(
            "one two three four five six seven eight nine ten",
            [{"title": "", "body": body, "publisher_description": description}],
            K,
        )
        is False
    )


def test_the_title_exempts_only_its_own_document() -> None:
    run = "alpha bravo charlie delta echo foxtrot golf hotel india juliet"
    own = PackDocument(title=run, body=run)
    other = PackDocument(title="unrelated", body=run)
    assert not violates(run, [own])
    assert violates(run, [own, other])  # the same run in a second document's body still drops


def test_a_short_text_or_an_empty_pack_never_violates() -> None:
    document = PackDocument(title="t", body="one two three four five six seven eight nine ten")
    assert not violates("one two three", [document])
    assert not violates("one two three four five six seven eight nine ten", [])
    assert not violates_ask_unit("one", [], [document])


def test_only_the_last_k_minus_1_served_words_carry_into_a_unit() -> None:
    source = "one two three four five six seven eight nine ten eleven"
    document = PackDocument(title="", body=source)
    # The first unit alone is 10 words of the source: it drops, so nothing is served from it.
    assert violates_ask_unit("one two three four five six seven eight nine ten", [], [document])
    # 9 served words and the next word of the source drop; 8 do not (the 10th-back served word is not carried).
    assert violates_ask_unit("ten", ["x one two three four five six seven eight nine"], [document])
    assert not violates_ask_unit("ten", ["two three four five six seven eight nine", "x"], [document])
    # A unit that continues the last 9 served words drops, wherever those words came from.
    assert violates_ask_unit("eleven", ["two three four five six seven eight nine ten"], [document])
    assert not violates_ask_unit("unrelated words here", ["two three four five six seven eight nine ten"], [document])


def test_a_summary_is_tested_as_its_lines_joined() -> None:
    document = PackDocument(title="", body="one two three four five six seven eight nine ten")
    lines = ["one two three four five", "six seven eight nine ten"]
    assert violates_summary(lines, document)
    assert guard_check.check_summary(lines, {"title": "", "body": document.body}, K)
    assert not violates_summary(["one two three four five"], document)


def test_the_version_string_names_k_the_normalizer_and_the_gate_rules() -> None:
    assert guard_version_string() == f"k10-norm{NORMALIZER_VERSION}-gate{GATE_RULES_VERSION}"
    assert guard_version_string(12) == f"k12-norm{NORMALIZER_VERSION}-gate{GATE_RULES_VERSION}"
    with pytest.raises(ValueError, match="k must be at least 1"):
        guard_version_string(0)


# ---- independence and agreement -----------------------------------------------------------------------------------


def test_the_second_implementation_shares_no_code_with_es_guard() -> None:
    """§2.2: the evaluation implementation is independent by design; it imports nothing from ``es``."""
    tree = ast.parse((ROOT / "eval" / "es_eval" / "guard_check.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not {m for m in imported if m == "es" or m.startswith("es.")}, imported


_TOKENS = st.sampled_from(
    ["the", "The", "state-run", "state", "run", "harbor\u2019s", "harbor's", "harbors", "\u201cquoted\u201d", '"q"',
     "&amp;", "\uff12\uff10\uff10", "200", "said,", "it", "\ufb01ve", "five", "\u00c9COLE", "\u00e9cole", "a\u2014b",
     "x", "y", "z", ".", "  ", "\n", "\u00a0"]
)  # fmt: skip
_TEXT = st.lists(_TOKENS, min_size=0, max_size=40).map(" ".join)


_DOCUMENT = st.tuples(_TEXT, _TEXT, st.one_of(st.none(), _TEXT))  # title, body, description


@settings(max_examples=300, deadline=None)
@given(text=_TEXT, parts=_DOCUMENT, served=st.lists(_TEXT, max_size=3), k=st.integers(1, 6))
def test_both_implementations_agree_on_generated_text(
    text: str, parts: tuple[str, str, str | None], served: list[str], k: int
) -> None:
    title, body, description = parts
    document = PackDocument(title=title, body=body, publisher_description=description)
    mapping = {"title": title, "body": body, "publisher_description": description}
    assert guard_check.normalized_words(text) == words(text)
    assert guard_check.check_text(text, [mapping], k) == violates(text, [document], k)
    assert guard_check.check_ask_unit(text, served, [mapping], k) == violates_ask_unit(text, served, [document], k)
