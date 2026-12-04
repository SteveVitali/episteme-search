"""The synthetic pages of M1.3's canary and display fixtures (spec §11.4.4 "Synthetic WARC": snippet directives and
canaries; §11.5.2's canary table; Part 02 §2.3; Part 04 §4.7's declared-description and snippet-directive rows):
``canary.warc.gz``.

- One page per description source, each also carrying the sources below it, so the precedence shows: JSON-LD
  ``description`` (with ``og:description`` and the ``description`` meta present), ``og:description`` (with the meta),
  the ``description`` meta alone, and a page with none.
- One page per snippet directive: meta ``nosnippet``, ``max-snippet:40``, ``max-snippet:0``, ``max-snippet:-1``, and
  an ``X-Robots-Tag: max-snippet:25`` header.
- One page per document canary class of §11.5.2: ``BODY`` and ``DESC`` (every full-text page), ``DENY_BODY`` (a
  ``noai`` page), ``TEASER_BODY`` (a paywalled page) and ``DENY_TEASER`` (a paywalled page of a ``metadata_only``
  outlet, whose headline and description carry it).

Every description is the body's first sentence followed by an authored sentence and the page's ``DESC`` canary, so the
content-quality guard's lede check passes and a truncated blurb is observable. Pages are authored over the test
registry's reserved hosts (I-6); M0.5's generator writes them byte for byte (``CANARY_FILES``).
"""

from __future__ import annotations

from dataclasses import replace

from tests.support.s4pages import _authored, _ld, _meta
from tests.support.warcgen import Page, canary, plant

__all__ = ["DESCRIPTION_SOURCE", "SNIPPET", "canary_page", "canary_pages"]

_G, _T, _L = "https://gazette.example", "https://tribune.test", "https://licensed-ledger.test"

# The page key → the description source that must win (Part 04 §4.7: JSON-LD, then OpenGraph, then the meta).
DESCRIPTION_SOURCE = {
    "disp-jsonld": "jsonld",
    "disp-og": "og",
    "disp-meta": "meta",
    "disp-none": None,
}
# The page key → the stored `blurb_max_chars` the directive gives (§2.3: nosnippet 0, max-snippet:N N, -1 or none null).
SNIPPET = {
    "disp-nosnippet": 0,
    "disp-max40": 40,
    "disp-max0": 0,
    "disp-unlimited": None,
    "disp-header25": 25,
    "disp-meta": None,
}


def _description(base: Page, cls: str = "DESC", word: str | None = None) -> str:
    lede = base.paragraphs[0].split(". ")[0] + "."
    return plant(
        f"{lede} Residents can read the full notice at the town hall this week.", word or canary(cls, base.key)
    )


def _page(
    key: str,
    url: str,
    *,
    sources: tuple[str, ...] = ("meta",),
    robots: str | None = None,
    head: str = "",
    headers: tuple[tuple[str, str], ...] = (),
) -> Page:
    base = _authored(key, url, description=None)
    desc = _description(base)
    if "jsonld" in sources:
        head += _ld({"@type": "NewsArticle", "headline": base.title, "description": desc})
    if "og" in sources:
        head += _meta("property", "og:description", desc if sources[0] == "og" else "An outranked description.")
    if "meta" in sources:
        head += _meta("name", "description", desc if sources[0] == "meta" else "An outranked meta description.")
    if robots is not None:
        head += _meta("name", "robots", robots)
    page = _authored(key, url, description=None, head=head, headers=headers)
    canaries = {k: v for k, v in page.canaries.items() if k != "DESC"} | (
        {"DESC": canary("DESC", key)} if sources else {}
    )
    return replace(page, description=desc if sources else "", canaries=canaries)


def _deny_teaser() -> Page:
    """A paywalled page of a ``metadata_only`` outlet: teaser-only and ``ai_input = deny``. Its headline and
    description carry ``DENY_TEASER``; its body, seen only at extraction, ``TEASER_BODY``."""
    key = "disp-deny-teaser"
    word = canary("DENY_TEASER", key)
    title = f"Ledger notice {word} on the harbor levy"
    base = _authored(key, f"{_L}/news/{key}", description=None, title=title)
    desc = _description(base, word=word)
    paywall = _ld({"@type": "NewsArticle", "isAccessibleForFree": False})
    page = _authored(key, base.url, description=desc, title=title, head=paywall)
    return _rebody(replace(page, canaries={"DENY_TEASER": word}), "TEASER_BODY")


def _rebody(p: Page, cls: str) -> Page:
    """``p`` with its body's ``BODY`` canary replaced by one of ``cls``."""
    word = canary(cls, p.key)
    last = p.paragraphs[-1]
    new_last = plant(last.rsplit(" The filing reference", 1)[0], word)
    canaries = {k: v for k, v in p.canaries.items() if k != "BODY"} | {cls: word}
    return replace(
        p, paragraphs=(*p.paragraphs[:-1], new_last), canaries=canaries,
        body_html=(p.body_html or "").replace(last, new_last) or None,
    )  # fmt: skip


def canary_pages() -> list[Page]:
    paywall = _ld({"@type": "NewsArticle", "isAccessibleForFree": False})
    return [
        _page("disp-jsonld", f"{_G}/news/disp-jsonld", sources=("jsonld", "og", "meta")),
        _page("disp-og", f"{_T}/news/disp-og", sources=("og", "meta")),
        _page("disp-meta", f"{_G}/news/disp-meta"),
        _page("disp-none", f"{_T}/news/disp-none", sources=()),
        _page("disp-nosnippet", f"{_G}/news/disp-nosnippet", robots="nosnippet"),
        _page("disp-max40", f"{_G}/news/disp-max40", robots="max-snippet:40"),
        _page("disp-max0", f"{_T}/news/disp-max0", robots="max-snippet:0"),
        _page("disp-unlimited", f"{_T}/news/disp-unlimited", robots="max-snippet:-1"),
        _page("disp-header25", f"{_G}/news/disp-header25", headers=(("X-Robots-Tag", "max-snippet:25"),)),
        _rebody(_page("disp-noai", f"{_T}/news/disp-noai", robots="noai"), "DENY_BODY"),
        _rebody(_page("disp-paywall", f"{_G}/news/disp-paywall", head=paywall), "TEASER_BODY"),
        _deny_teaser(),
    ]


def canary_page(key: str) -> Page:
    return next(p for p in canary_pages() if p.key == key)
