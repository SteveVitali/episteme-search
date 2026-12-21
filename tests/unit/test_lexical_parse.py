"""The lexical leg's pure parts (M1.4; REQ-C2-03, REQ-C2-04; spec Part 05 §5.2.2, §5.2.4): reading the canonical
tsquery text, the relaxation's lexemes and arithmetic, the statement's predicates, and the settings loader.

The canonical texts are what ``websearch_to_tsquery('english', q)::text`` prints on the pinned image (the database
tests run the parse for real)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from uuid import UUID

import pytest

from es.config.search import LexicalSettings, SearchConfigError, load_search_settings, parse_search_settings
from es.search import lexical
from es.search.lexical import (
    LIST_LENGTH,
    RANK_CAP,
    And,
    Lexeme,
    LexicalFilters,
    Or,
    QueryParseError,
    SqlLexicalRetriever,
    level_sql,
    parse_tsquery,
    rarest,
    relaxed_tsquery,
    render,
)

SETTINGS = LexicalSettings()


@pytest.mark.parametrize(
    ("text", "free", "hard", "branches", "usable"),
    [
        ("'covid' <-> '-19' & 'vaccin' & 'mandat'", ("vaccin", "mandat"), ["'covid' <-> '-19'"], 1, True),
        ("'suprem' <-> 'court' & 'rule' & !'abort'", ("rule",), ["'suprem' <-> 'court'", "!'abort'"], 1, True),
        ("'cat' | 'dog'", (), [], 2, True),
        ("", (), [], 0, False),
        ("!'b'", (), ["!'b'"], 1, False),
        ("!'a' & !'b'", (), ["!'a'", "!'b'"], 1, False),
        ("'cat' <3> 'hat' & 'mayor'", ("mayor",), ["'cat' <3> 'hat'"], 1, True),
        ("'senat' & !( 'tax' <-> 'bill' ) & 'budget' & 'vote'", ("senat", "budget", "vote"),
         ["!( 'tax' <-> 'bill' )"], 1, True),
        ("'b' | 'c' <-> 'd'", (), [], 2, True),
        ("'a' | !'b'", (), [], 2, False),  # an or branch that is only a negation
        ("'rain' & 'rain' & 'snow'", ("rain", "snow"), [], 1, True),  # distinct
        ("'o''brien' & 'path/to/file.html'", ("o'brien", "path/to/file.html"), [], 1, True),
    ],
)  # fmt: skip
def test_the_canonical_text_reads_into_its_parts(
    text: str, free: tuple[str, ...], hard: list[str], branches: int, usable: bool
) -> None:
    parsed = parse_tsquery(text)
    assert parsed.free == free
    assert [render(h) for h in parsed.hard] == hard
    assert len(parsed.branches) == branches
    assert parsed.usable is usable


@pytest.mark.parametrize("text", ["'a' &", "( 'a'", "'a' 'b'", "'a':*", "& 'a'", "'a' # 'b'", "'unterminated"])
def test_text_that_is_not_canonical_is_refused(text: str) -> None:
    with pytest.raises(QueryParseError):
        parse_tsquery(text)


def test_precedence_is_not_then_phrase_then_and_then_or() -> None:
    parsed = parse_tsquery("'a' & 'b' <-> 'c' | !'d' & 'e'")
    assert len(parsed.branches) == 2
    assert render(parsed.branches[0]) == "'a' & ( 'b' <-> 'c' )"
    assert render(parsed.branches[1]) == "!'d' & 'e'"


@pytest.mark.parametrize(("n", "k"), [(3, 2), (4, 3), (5, 3), (6, 4), (7, 5), (8, 5)])
def test_k_is_the_ceiling_of_three_fifths(n: int, k: int) -> None:
    assert SETTINGS.required(n) == k == (3 * n + 4) // 5


def test_the_rarest_lexemes_order_by_ndoc_then_text_and_a_missing_one_counts_zero() -> None:
    free = ["zeta", "alpha", "mid", "beta", "c1", "c2", "c3", "c4", "c5", "c6"]
    ndoc = {"alpha": 50, "zeta": 1, "mid": 5, "beta": 5}
    assert rarest(free, ndoc) == ["c1", "c2", "c3", "c4", "c5", "c6", "zeta", "beta"]
    assert rarest(free, {}) == sorted(free)[:8]  # an empty lexeme_df: text order


def test_the_relaxed_query_is_every_k_combination_and_keeps_the_hard_parts() -> None:
    parsed = parse_tsquery("'a' & 'b' & 'c' & 'd' & 'e' & 'f' & 'g' & 'h' & 'i' & 'j' & 'p' <-> 'q' & !'x'")
    relaxed = relaxed_tsquery(parsed, {}, SETTINGS)
    assert relaxed is not None
    reparsed = parse_tsquery(relaxed)
    (branch,) = reparsed.branches  # one AND: (the OR of combinations) & phrase & negation
    assert isinstance(branch, And)
    combos = branch.items[0]
    assert isinstance(combos, Or)
    assert len(combos.items) == 56  # C(8, 5), the most there can be
    clauses = [c for c in combos.items if isinstance(c, And)]
    assert len(clauses) == 56 and all(len(c.items) == 5 for c in clauses)
    used = {lex.text for c in clauses for lex in c.items if isinstance(lex, Lexeme)}
    assert used == set("abcdefgh")  # the 8 rarest (text order with an empty table): i and j dropped
    assert [render(h) for h in branch.items[1:]] == ["'p' <-> 'q'", "!'x'"]


def test_no_relaxation_for_or_or_fewer_than_three_free_lexemes() -> None:
    assert relaxed_tsquery(parse_tsquery("'a' & 'b' & 'p' <-> 'q'"), {}, SETTINGS) is None
    assert relaxed_tsquery(parse_tsquery("'a' & 'b' & 'c' | 'd'"), {}, SETTINGS) is None
    assert relaxed_tsquery(parse_tsquery("'a' & 'b' & 'c'"), {}, SETTINGS) == (
        "( 'a' & 'b' ) | ( 'a' & 'c' ) | ( 'b' & 'c' )"
    )


def test_a_lexeme_is_quoted_so_it_is_not_normalized_again() -> None:
    parsed = parse_tsquery("'o''brien' & 'back\\\\slash' & 'run'")
    assert parsed.free == ("o'brien", "back\\slash", "run")
    assert relaxed_tsquery(parsed, {}, SETTINGS) == (
        "( 'back\\\\slash' & 'o''brien' ) | ( 'back\\\\slash' & 'run' ) | ( 'o''brien' & 'run' )"
    )


LO = datetime(2026, 1, 1, tzinfo=UTC)


def test_the_statement_sends_only_the_predicates_in_use() -> None:
    bare = level_sql(LexicalFilters(LO), exclude_level1=False)
    for absent in ("published_at <", "outlet_id", "EXISTS", "<> ALL"):
        assert absent not in bare
    assert "listable AND published_at >= %(lo)s" in bare
    assert f"LIMIT {RANK_CAP + 1}" in bare and f"LIMIT {RANK_CAP})" in bare and f"LIMIT {LIST_LENGTH}" in bare
    assert "ts_rank(t.tsv_head, %(tq)s::tsquery, 1)" in bare
    assert "ORDER BY r DESC, t.published_at DESC, t.document_id" in bare
    full = level_sql(
        LexicalFilters(
            LO, published_before=LO, sources=(UUID(int=1),), exclude_sources=(UUID(int=2),), ai_eligible=True
        ),
        exclude_level1=True,
    )
    where = full[full.index("WHERE") : full.index("ORDER BY")]  # every filter inside m, before its LIMIT
    for present in ("published_at < %(hi)s", "outlet_id = ANY (%(src)s", "NOT (outlet_id = ANY (%(ex)s",
                    "s.ai_input AND NOT s.teaser_only", "document_id <> ALL (%(level1)s"):  # fmt: skip
        assert present in where
    assert "outlet_id = ANY" in level_sql(LexicalFilters(LO, sources=()), exclude_level1=False)  # empty: no widening


def test_the_lower_bound_is_the_later_of_the_window_start_and_published_after() -> None:
    earlier, later = LO - timedelta(days=30), LO + timedelta(days=1)
    assert LexicalFilters(LO).lo == LO
    assert LexicalFilters(LO, published_after=earlier).lo == LO  # a request never reaches before the window (I-2)
    assert LexicalFilters(LO, published_after=later).lo == later
    assert LexicalFilters(LO, sources=()).matches_nothing and not LexicalFilters(LO).matches_nothing


def test_the_retriever_reads_the_reviewed_settings_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert SqlLexicalRetriever().settings == load_search_settings().lexical
    edited = tmp_path / "search.toml"
    edited.write_text(
        '[lexical]\nrelax_min_hits = 7\nrelax_fraction = "1/2"\n[dense]\ncandidates = 200\n'
        "[fusion]\nrrf_weights = [1, 1]\n[rerank]\nrerank_enabled = true\nrerank_window = 50\n"
        "[recency]\nrecency_floor = 0.75\nrecency_half_life_h = 72\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(lexical, "load_search_settings", lambda: load_search_settings(edited))
    assert SqlLexicalRetriever().settings == LexicalSettings(7, Fraction(1, 2))
    assert SqlLexicalRetriever(LexicalSettings()).settings == LexicalSettings()  # a test's own settings win


def test_the_shipped_settings_are_the_spec_values() -> None:
    shipped = {
        "lexical": {"relax_min_hits": 20, "relax_fraction": "3/5"},
        "dense": {"candidates": 200},  # M1.5
        "fusion": {"rrf_weights": [1, 1]},  # M1.6a: §5.1.4's launch values
        "rerank": {"rerank_enabled": False, "rerank_window": 50},  # M3.9: the rerank gate (ADR-058)
        "recency": {"recency_floor": 0.75, "recency_half_life_h": 336},  # M1.9: the recency grid's adopted half-life
    }
    assert load_search_settings() == parse_search_settings(shipped)
    assert load_search_settings().lexical == LexicalSettings(20, Fraction(3, 5))


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"lexical": {"relax_min_hits": 20}},
        {"lexical": {"relax_min_hits": 20, "relax_fraction": "3/5", "extra": 1}},
        {"lexical": {"relax_min_hits": 0, "relax_fraction": "3/5"}},
        {"lexical": {"relax_min_hits": True, "relax_fraction": "3/5"}},
        {"lexical": {"relax_min_hits": 20, "relax_fraction": 0.6}},
        {"lexical": {"relax_min_hits": 20, "relax_fraction": "5/5"}},
        {"lexical": {"relax_min_hits": 20, "relax_fraction": "3/0"}},
        {"lexical": {"relax_min_hits": 20, "relax_fraction": "3/5"}, "dense": {}},
    ],
)
def test_a_missing_unknown_or_out_of_range_setting_is_refused(data: dict[str, object]) -> None:
    with pytest.raises(SearchConfigError):
        parse_search_settings(data)


def test_an_unreadable_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SearchConfigError):
        load_search_settings(tmp_path / "missing.toml")
