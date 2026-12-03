"""The synthetic pages of M0.8's pipeline fixtures (spec §11.4.4 "Synthetic WARC", §11.5.2's canaries; AC 5, 6, 12,
13, 14): ``handoff.warc.gz`` holds exactly the four pages of REQ-A2-02's handoff (a listed English page, a listed
Spanish page, an unlisted page and a denylisted page), and ``pipeline.warc.gz`` the rest: two full-text pages, a
``crawl_blocked`` outlet's page, an AP-dateline page, an ``isAccessibleForFree: false`` page and a
page that fails the content-quality guard, whose bodies carry ``TEASER_BODY`` canaries, a ``noai`` page whose body
carries a ``DENY_BODY`` canary, and a bylined page whose body holds a telephone number and an email address that
no stored metadata may carry.

Every page is authored over the test registry's reserved hosts (I-6). M0.5's generator writes both files byte for
byte; the tests read the pages by key (``pipeline_page``).
"""

from __future__ import annotations

from dataclasses import replace

from tests.support.s4pages import _authored, _ld, _meta
from tests.support.warcgen import Page, canary, page, plant

__all__ = ["handoff_pages", "pipeline_page", "pipeline_pages"]

_G, _T, _C = "https://gazette.example", "https://tribune.test", "https://capitol-bulletin.test"


def _canaried(p: Page, cls: str) -> Page:
    """``p`` with the body's ``BODY`` canary replaced by one of ``cls`` (the class its body falls under)."""
    word = canary(cls, p.key)
    paragraphs = [*p.paragraphs[:-1], plant(p.paragraphs[-1].rsplit(" The filing reference", 1)[0], word)]
    canaries = {k: v for k, v in p.canaries.items() if k != "BODY"} | {cls: word}
    body = (p.body_html or "").replace(p.paragraphs[-1], paragraphs[-1])
    return replace(p, paragraphs=tuple(paragraphs), canaries=canaries, body_html=body or None)


def handoff_pages() -> list[Page]:
    return [
        page("handoff-english", f"{_G}/news/handoff-library-hours"),
        page("handoff-spanish", f"{_G}/es/handoff-mercado", lang="es"),
        page("handoff-unlisted", "https://unlisted.example/story/handoff"),
        page("handoff-denylisted", "https://aggregator.example/roundup/handoff"),
    ]


def pipeline_pages() -> list[Page]:
    dateline = "<p>ELM HARBOR (AP) — The harbor authority opened its new ferry dock on Saturday morning.</p>"
    return [
        _authored("pipe-council", f"{_G}/news/pipe-council-budget"),
        _authored("pipe-transit", f"{_T}/news/pipe-transit-plan"),
        page("pipe-blocked", "https://blocked-courier.test/news/pipe-harbor"),
        _canaried(_authored("pipe-wire", f"{_G}/news/pipe-wire-ferry", h1=False, before=dateline), "TEASER_BODY"),
        _canaried(
            _authored(
                "pipe-paywall",
                f"{_T}/news/pipe-paywall",
                head=_ld({"@type": "NewsArticle", "isAccessibleForFree": False}),
            ),
            "TEASER_BODY",
        ),
        _canaried(  # the description shares no lede with the body: the guard's lede check fails
            _authored("pipe-guard", f"{_C}/releases/pipe-guard", description="Kwyjibo zyzzyva quokka xylyl."),
            "TEASER_BODY",
        ),
        _canaried(
            _authored("pipe-noai", f"{_C}/releases/pipe-noai", head=_meta("name", "robots", "noai")), "DENY_BODY"
        ),
        _authored(
            "pipe-byline",
            f"{_G}/news/pipe-byline",
            head=_meta("name", "author", "Lena Example"),
            after="<p>Questions go to the clerk at 555-201-4477 or clerk-office@gazette.example before noon.</p>",
        ),
    ]


def pipeline_page(key: str) -> Page:
    return next(p for p in [*handoff_pages(), *pipeline_pages()] if p.key == key)
