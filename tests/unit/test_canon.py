"""``url_canon/1`` (spec Part 04 §4.8; REQ-A3-01, REQ-C3-11, REQ-A1-04; M0.7 AC 1).

The first group is the ported canonicalizer's conformance cases (the source HUMAN-H21 pins), case for case, with the
port's inputs and expected outputs (38 assertions). Its six redirect-chain assertions have no counterpart: §4.8
"Redirects" — CC-NEWS stores final responses and nothing is fetched, so no redirect arises (ADR-008). The port's
``source_key`` assertion reads the registrable domain the key is computed from (the outlet's ``source_key`` is M0.4's
registry column). The rest covers what the port's spec left implicit: the version on every key, ``identity``, and the
``id_params`` configuration.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from es import ids
from es.config.url_canon import UrlCanonConfigError, load_id_params
from es.ingest import canon
from es.ingest.canon import (
    VERSION,
    Adopt,
    CanonError,
    CanonicalUrl,
    Refused,
    SyndicatesFrom,
    UrlCanonicalizer,
    canonicalize,
)

ROOT = Path(__file__).resolve().parents[2]
CANON = UrlCanonicalizer({"news.example.com": frozenset({"id"})})


def url(raw: str) -> str:
    return CANON.canonicalize(raw).url


# ---------------------------------------------------------------------------------------- the port's cases (38)

RFC_3986 = [
    ("HTTP://Example.COM/a", "http://example.com/a"),
    ("https://example.com:443/a", "https://example.com/a"),
    ("http://example.com:80", "http://example.com/"),
    ("https://example.com:8443/a", "https://example.com:8443/a"),
    ("https://example.com/%7euser/%2d/%3a", "https://example.com/~user/-/%3A"),
    ("https://example.com/a/./b/../c", "https://example.com/a/c"),
    ("https://example.com/a/b/..", "https://example.com/a/"),
    ("https://user:pw@example.com/a", "https://example.com/a"),
    ("https://example.com./a#section-2", "https://example.com/a"),
    ("https://bücher.example.com/a", "https://xn--bcher-kva.example.com/a"),
]


@pytest.mark.parametrize(("raw", "expected"), RFC_3986)
def test_rfc_3986_normalization_folds_case_percent_encoding_dot_segments_and_ports(raw: str, expected: str) -> None:
    assert url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "ftp://example.com/a",
        # The port's review B1: what its URI parser cannot parse is refused, never keyed.
        "https://example.com/a b",
        "https://example.com/a|b",
        "https://example.com/%zz",
        "/relative/only",
    ],
)
def test_a_non_http_unparseable_or_relative_url_is_refused(raw: str) -> None:
    with pytest.raises(CanonError):
        CANON.canonicalize(raw)


def test_tracking_parameters_are_dropped_by_the_deny_list_and_kept_by_name_under_id_params() -> None:
    assert url("https://example.com/a?utm_source=x&id=7&fbclid=y&gclid=z") == "https://example.com/a?id=7"
    assert url("https://example.com/a?utm_medium=a&utm_campaign=b") == "https://example.com/a"
    assert url("https://example.com/a?page=2&id=7") == "https://example.com/a?page=2&id=7"
    assert url("https://news.example.com/a?page=2&id=7&utm_x=1") == "https://news.example.com/a?id=7"


def test_a_hosts_id_params_rule_bumps_the_version_its_keys_carry() -> None:
    a = UrlCanonicalizer({"news.example.com": frozenset({"id"})})
    b = UrlCanonicalizer({"news.example.com": frozenset({"id", "page"})})
    assert a.canonicalize("https://news.example.com/a?id=7").version.startswith(f"{VERSION}+idp.")
    assert (
        a.canonicalize("https://news.example.com/a?id=7").version
        != b.canonicalize("https://news.example.com/a?id=7").version
    )
    assert a.canonicalize("https://other.example.com/a?id=7").version == VERSION


def test_every_key_carries_the_version_and_its_registrable_domain() -> None:
    c = CANON.canonicalize("https://www.Example.com/a?utm_source=x")
    assert c.url_key == "www.example.com/a"
    assert c.version == VERSION
    assert c.registrable_domain == "example.com"  # the port's source_key "domain:example.com" is computed from it
    assert f"domain:{c.registrable_domain}" == "domain:example.com"


PAGE = CANON.canonicalize("https://example.com/politics/2026/10/story?utm_source=x")


def test_rel_canonical_is_adopted_on_the_same_registrable_domain_only() -> None:
    assert CANON.link(PAGE, "https://www.example.com/politics/2026/10/story", amp=False) == Adopt(
        CANON.canonicalize("https://www.example.com/politics/2026/10/story")
    )
    relative = CANON.link(PAGE, "../10/story-v2", amp=False)
    assert isinstance(relative, Adopt) and relative.canonical.url == "https://example.com/politics/2026/10/story-v2"
    cross = CANON.link(PAGE, "https://wire.example.org/a/story", amp=False)
    assert isinstance(cross, SyndicatesFrom) and cross.origin.registrable_domain == "example.org"


def test_rel_canonical_refuses_a_home_or_section_root_and_a_4xx() -> None:
    assert isinstance(CANON.link(PAGE, "https://example.com/", amp=False), Refused)
    assert isinstance(CANON.link(PAGE, "/politics/", amp=False), Refused)
    assert isinstance(CANON.link(PAGE, "/politics", amp=False), Refused)
    assert CANON.link(PAGE, "/politics/2026/10/other", amp=False, status=404) == Refused("4xx")
    assert isinstance(CANON.link(PAGE, "/politics/2026/10/other", amp=False, status=200), Adopt)


def test_an_amp_cache_page_resolves_across_hosts_and_any_other_page_records_a_prior_only() -> None:
    amp = CANON.canonicalize("https://example-com.cdn.ampproject.org/c/s/example.com/a/story")
    assert isinstance(CANON.link(amp, "https://example.com/a/story", amp=True), Adopt)
    assert isinstance(CANON.link(amp, "https://example.com/a/story", amp=False), SyndicatesFrom)
    # an AMP page off an AMP cache claiming another domain's URL is a prior, never a merge
    other = CANON.canonicalize("https://amp.example.net/a/story")
    assert isinstance(CANON.link(other, "https://example.com/a/story", amp=True), SyndicatesFrom)


def test_a_site_root_is_refused_on_any_host_of_the_domain_and_with_a_query() -> None:
    assert isinstance(CANON.link(PAGE, "https://www.example.com/", amp=False), Refused)
    assert isinstance(CANON.link(PAGE, "https://example.com/?from=home", amp=False), Refused)


def test_a_section_root_on_a_sibling_host_is_refused_and_the_same_article_there_is_adopted() -> None:
    """The paths are compared across the hosts of one registrable domain: a section root on ``www.`` is a root, the
    page's own path on ``www.`` is the article."""
    assert isinstance(CANON.link(PAGE, "https://www.example.com/politics", amp=False), Refused)
    assert isinstance(CANON.link(PAGE, "https://www.example.com/politics/2026/", amp=False), Refused)
    adopted = CANON.link(PAGE, "https://www.example.com/politics/2026/10/story", amp=False)
    assert isinstance(adopted, Adopt)
    assert adopted.canonical.url_key == "www.example.com/politics/2026/10/story"
    assert isinstance(CANON.link(PAGE, "https://www.example.com/politics?page=2", amp=False), Adopt)


def test_a_host_without_a_registrable_domain_is_the_same_site_only_as_itself() -> None:
    page = CANON.canonicalize("http://192.0.2.7/news/story")
    assert isinstance(CANON.link(page, "http://192.0.2.7/news/story-full", amp=False), Adopt)
    assert isinstance(CANON.link(page, "http://192.0.2.7/news", amp=False), Refused)
    assert isinstance(CANON.link(page, "http://198.51.100.9/news/story", amp=False), SyndicatesFrom)


def test_canonicalization_lives_in_one_module() -> None:
    """The port's "the tip's two canonicalization rules are absent": no module of es/ but canon.py defines a
    ``canonicalize`` or carries the tracking deny-list (one function for ingest and EP-03, REQ-C3-11)."""
    offenders = []
    for path in sorted((ROOT / "es").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel == "es/ingest/canon.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "canonicalize":
                offenders.append(f"{rel}: def canonicalize")
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "fbclid" in node.value:
                offenders.append(f"{rel}: the tracking deny-list")
    assert offenders == []


# ------------------------------------------------------------------------------------------- beyond the port


def test_the_key_hash_is_the_first_16_bytes_of_sha256_of_the_key() -> None:
    c = canonicalize("https://example.com/a")
    assert c.url_key == "example.com/a"
    assert c.url_key_hash == ids.url_key_hash("example.com/a") == bytes.fromhex("036cbe16b0015b0a30d733ca981c8ebb")


def test_www_and_other_parameters_are_never_stripped() -> None:
    assert canonicalize("https://www.example.com/a?b=1&a=2").url_key == "www.example.com/a?b=1&a=2"
    assert canonicalize("https://example.com/a").url_key != canonicalize("https://www.example.com/a").url_key


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  https://example.com/a  ", "https://example.com/a"),  # trimmed
        ("https://example.com", "https://example.com/"),
        ("https://example.com/a?", "https://example.com/a"),  # an empty query is dropped
        ("https://example.com/a?&&x=1&", "https://example.com/a?x=1"),
        ("https://example.com/a?UTM_Source=x&Fbclid=y&q=1", "https://example.com/a?q=1"),  # names compared lower case
        ("https://example.com/a?q=%7e%2f", "https://example.com/a?q=~%2F"),
        ("https://example.com/../a", "https://example.com/a"),
        ("https://example.com/café", "https://example.com/café"),  # non-ASCII is kept (the URI's "other")
        ("https://example.com:/a", "https://example.com/a"),
        ("http://example.com:443/a", "http://example.com:443/a"),  # only the scheme's own default port is dropped
    ],
)
def test_edge_cases_of_the_rules(raw: str, expected: str) -> None:
    assert canonicalize(raw).url == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https:///a",  # no host
        "https://example.com:8x/a",  # not a port
        "https://example.com:\u0668\u0660/a",  # digits, but not ASCII ones
        "https://exa mple.com/a",
        "mailto:someone@example.com",
        "https://example.com/a?q=<b>",
        "https://example.com/a[1]",  # brackets only in a query
    ],
)
def test_more_refusals(raw: str) -> None:
    with pytest.raises(CanonError):
        canonicalize(raw)


def test_brackets_are_allowed_in_a_query() -> None:
    assert canonicalize("https://example.com/a?f[]=1").url == "https://example.com/a?f[]=1"


def test_the_fetched_url_is_kept_and_an_adopted_canonical_is_the_identity() -> None:
    fetched = "https://example.com/politics/story?utm_source=x"
    adopted = CANON.identity(fetched, "https://www.example.com/politics/story")
    assert adopted.fetched_url == fetched
    assert adopted.canonical.url_key == "www.example.com/politics/story"
    assert adopted.syndicates_from is None


def test_a_cross_domain_canonical_leaves_the_fetched_identity_and_gives_a_hint() -> None:
    hinted = CANON.identity("https://example.com/a/story", "https://wire.example.org/s/story")
    assert hinted.canonical.url_key == "example.com/a/story"
    assert hinted.syndicates_from is not None and hinted.syndicates_from.url_key == "wire.example.org/s/story"
    refused = CANON.identity("https://example.com/a/story", "https://example.com/a/")
    assert refused.canonical.url_key == "example.com/a/story" and isinstance(refused.link, Refused)
    bare = CANON.identity("https://example.com/a/story", None)
    assert bare.canonical.url_key == "example.com/a/story" and bare.link is None


def test_a_page_on_an_amp_cache_is_an_amp_page() -> None:
    """``identity`` has no AMP flag to read: a page served from an AMP cache is an AMP page (ADR-008)."""
    cached = CANON.identity(
        "https://example-com.cdn.ampproject.org/c/s/example.com/a/story", "https://example.com/a/story"
    )
    assert cached.canonical.url_key == "example.com/a/story"
    assert isinstance(cached.link, Adopt)


def test_an_unusable_canonical_is_refused_and_a_refused_fetched_url_raises() -> None:
    assert isinstance(CANON.identity("https://example.com/a", "ftp://example.com/b").link, Refused)
    with pytest.raises(CanonError):
        CANON.identity("not a url", None)


def test_the_canonical_url_is_a_value() -> None:
    a = CanonicalUrl("https://example.com/a", "example.com/a", "example.com", VERSION)
    assert a == canonicalize("https://example.com/a")
    assert a.url_key_hash == ids.url_key_hash("example.com/a")


# ------------------------------------------------------------------------------------------- the configuration


def test_the_shipped_id_params_are_empty_at_launch_and_the_default_canonicalizer_reads_them() -> None:
    assert load_id_params() == {}
    assert canon.default_canonicalizer().version_of("example.com") == VERSION


def test_an_id_params_rule_loads(tmp_path: Path) -> None:
    path = tmp_path / "url_canon.toml"
    path.write_text('[id_params]\n"news.example.com" = ["id", "page"]\n')
    rules = load_id_params(path)
    assert rules == {"news.example.com": frozenset({"id", "page"})}
    assert UrlCanonicalizer(rules).canonicalize("https://news.example.com/a?x=1&page=2").url_key == (
        "news.example.com/a?page=2"
    )


@pytest.mark.parametrize(
    "text",
    [
        "[other]\n",
        '[id_params]\n"News.Example.com" = ["id"]\n',
        '[id_params]\n"news.example.com" = []\n',
        '[id_params]\n"news.example.com" = ["ID"]\n',
        '[id_params]\n"news.example.com" = ["id", "id"]\n',
        '[id_params]\n"news.example.com" = "id"\n',
    ],
)
def test_a_malformed_id_params_rule_is_refused(tmp_path: Path, text: str) -> None:
    path = tmp_path / "url_canon.toml"
    path.write_text(text)
    with pytest.raises(UrlCanonConfigError):
        load_id_params(path)
