"""The synthetic pages of S4's fixtures (M0.6; spec §11.4.4 "Synthetic WARC": every date source, naive, date-only,
future-dated, URL-dated, crawl-dated and no-date pages, a backfilled capture, a menu-only video page and an article,
snippet directives, one page per rights channel and per wire or access trigger, and a looping and a poison record).

Every page is authored here over the test registry's reserved hosts, from M0.5's invented vocabulary; no page imitates
a real outlet (I-6). M0.5's generator writes them into ``tests/fixtures/warc/extract.warc.gz`` (``S4_FILES``), byte for
byte. Expected values live in the tests, which read the pages by key (``s4_page``).

The two fault pages carry a marker comment that only the test child (``tests/support/extract_faults.py``) acts on:
the product's child parses them as ordinary pages.
"""

from __future__ import annotations

import html
import json
from dataclasses import replace
from typing import Any

from tests.support.warcgen import DATE, Page, english_paragraphs, page

__all__ = ["FAULT_MARKER", "s4_page", "s4_pages"]

FAULT_MARKER = "es-fixture-fault:"
BACKFILL_DATE = "2025-10-20T06:00:00Z"  # synthetic capture times of the two older captures (not observation dates)
RECENT_BACKFILL_DATE = "2025-11-20T06:00:00Z"
_SECTIONS = (
    "Local news", "Town council", "Schools", "Weather", "Harbor", "Sports", "Arts and culture", "Obituaries",
    "Opinion", "Business", "Transit", "Parks", "Community calendar", "Contact the newsroom",
)  # fmt: skip


def _ld(obj: dict[str, Any]) -> str:
    # No "@context": the readers key on "@type" alone, and the fixtures carry no URL outside .example and .test.
    return f'<script type="application/ld+json">{json.dumps(obj)}</script>'


def _meta(attribute: str, value: str, content: str) -> str:
    return f'<meta {attribute}="{value}" content="{html.escape(content)}">'


def _authored(
    key: str,
    url: str,
    *,
    head: str = "",
    title: str | None = "default",
    description: str | None = "lede",
    before: str = "",
    after: str = "",
    outside: str = "",
    headers: tuple[tuple[str, str], ...] = (),
    warc_date: str = DATE,
    h1: bool = True,
    lang: str = "en",
) -> Page:
    """An article page: M0.5's prose with an authored head. ``description`` "lede" is the body's first sentence (the
    guard's lede check passes); None leaves the page without one. ``before``/``after`` go inside the article,
    ``outside`` after it."""
    base = page(key, url)
    heading = base.title if title == "default" else title
    first_sentence = base.paragraphs[0].split(". ")[0] + "."
    desc = first_sentence if description == "lede" else description
    head_html = f'<meta charset="utf-8">{f"<title>{html.escape(heading)}</title>" if heading else ""}'
    head_html += _meta("name", "description", desc) if desc else ""
    head_html += head
    paragraphs = "".join(f"<p>{p}</p>" for p in base.paragraphs)
    top = f"<h1>{html.escape(heading)}</h1>" if heading and h1 else ""
    body = f"<article>{top}{before}{paragraphs}{after}</article>{outside}"
    return replace(
        base,
        lang=lang,
        title=heading or "",
        description=desc or "",
        head=head_html,
        body_html=body,
        headers=headers,
        warc_date=warc_date,
    )


def _dates() -> list[Page]:
    g = "https://gazette.example"
    t = "https://tribune.test"
    c = "https://capitol-bulletin.test"
    return [
        _authored(
            "date-jsonld",
            f"{g}/news/harbor-dredging",
            head=_ld(
                {
                    "@type": "NewsArticle",
                    "headline": "Harbor dredging to start in spring",
                    "datePublished": "2026-01-30T08:15:00-05:00",
                    "dateModified": "2026-01-30T15:00:00Z",
                }
            ),
        ),
        _authored(
            "date-og", f"{g}/news/pool", head=_meta("property", "article:published_time", "2026-01-29T22:00:00+02:00")
        ),
        _authored(
            "date-itemprop", f"{t}/news/library", head=_meta("itemprop", "datePublished", "2026-01-28T09:00:00Z")
        ),
        _authored("date-pubdate", f"{t}/news/footbridge", head=_meta("name", "pubdate", "2026-01-27T10:30:00Z")),
        _authored(
            "date-parsely", f"{c}/releases/garden", head=_meta("name", "parsely-pub-date", "2026-01-26T11:45:00Z")
        ),
        _authored("date-sailthru", f"{c}/releases/snow", head=_meta("name", "sailthru.date", "2026-01-25T12:00:00Z")),
        _authored(
            "date-naive", f"{g}/news/market", head=_meta("property", "article:published_time", "2026-01-30T07:00:00")
        ),
        _authored(
            "date-only", f"{t}/news/transit-vote", head=_ld({"@type": "NewsArticle", "datePublished": "2026-01-24"})
        ),
        _authored(
            "date-future-skipped",
            f"{g}/news/fireworks",
            head=_ld({"@type": "NewsArticle", "datePublished": "2026-02-02T00:00:00Z"})
            + _meta("property", "article:published_time", "2026-01-30T18:00:00Z"),
        ),
        _authored(
            "date-near-future",
            f"{g}/news/ferry",
            head=_ld({"@type": "NewsArticle", "datePublished": "2026-02-01T23:00:00Z"}),
        ),
        _authored("date-url-slash", f"{g}/2026/01/23/harbor-plan"),
        _authored("date-url-dash", f"{t}/news/2026-01-22-bridge-repairs"),
        _authored("date-url-compact", f"{c}/releases/20260121/grant-awarded"),
        _authored("date-url-future", f"{g}/2026/03/01/spring-fair"),
        _authored(
            "date-none",
            f"{t}/news/no-date-story",
            headers=(("Last-Modified", "Wed, 21 Jan 2026 07:28:00 GMT"),),
            before='<p>Posted <time datetime="2026-01-20T09:00:00Z">January 20</time>.</p>',
        ),
        _authored(
            "date-backfill",
            f"{g}/news/autumn-budget",
            head=_ld({"@type": "NewsArticle", "datePublished": "2025-10-19T15:00:00Z"}),
            warc_date=BACKFILL_DATE,
        ),
        _authored(
            "date-backfill-recent",
            f"{t}/news/winter-plan",
            head=_ld({"@type": "NewsArticle", "datePublished": "2025-11-19T15:00:00Z"}),
            warc_date=RECENT_BACKFILL_DATE,
        ),
    ]


def _fields() -> list[Page]:
    g = "https://gazette.example"
    t = "https://tribune.test"
    authors: list[object] = [
        {"@type": "Person", "name": "Avery Quill"},
        {"@type": "Person", "name": "desk@gazette.example"},
        {"@type": "Person", "name": "https://gazette.example/staff/rowan"},
        {"@type": "Person", "name": "20260131"},
        "Rowan Ember",
        *({"@type": "Person", "name": f"Reporter Number {n}"} for n in range(1, 11)),
    ]
    long_title = " ".join(["Council approves the footbridge plan after a long hearing"] * 6)
    long_description = " ".join(english_paragraphs("fields-description", 80))
    return [
        _authored(
            "fields-jsonld",
            f"{g}/news/fields-jsonld",
            title="Footbridge plan approved | Example Gazette",
            head=_ld(
                {
                    "@type": "NewsArticle",
                    "headline": long_title,
                    "author": authors,
                    "articleSection": ["Local News & Notes", "Other"],
                    "description": long_description,
                    "inLanguage": "en-US",
                }
            )
            + '<link rel="canonical" href="/news/fields-jsonld?ref=canonical">',
        ),
        _authored(
            "fields-og",
            f"{t}/news/fields-og",
            head=_meta("property", "og:title", "Harbor plan wins approval")
            + _meta("property", "article:author", "https://tribune.test/staff/avery-quill")
            + _meta("name", "author", "Avery Quill")
            + _meta("property", "article:section", "Town Hall")
            + _meta("property", "og:description", "The harbor plan won approval on Tuesday evening."),
        ),
        _authored(
            "fields-title-suffix",
            f"{g}/news/fields-title",
            title="Pool hours extended | Example Gazette",
            head=_meta("property", "og:site_name", "Example Gazette"),
        ),
        _authored("fields-no-title", f"{g}/news/untitled", title=None),
        _authored("fields-no-description", f"{t}/news/no-description", description=None),
        _authored(
            "fields-long-author",
            f"{t}/news/long-author",
            head=_meta("name", "author", "A" + "very long name " * 8) + _meta("name", "author", "Rowan Ember"),
        ),
    ]


def _rights() -> list[Page]:
    g = "https://gazette.example"
    t = "https://tribune.test"
    w = "https://wire-desk.example"
    return [
        _authored("snippet-nosnippet", f"{g}/news/snippet-none", head=_meta("name", "robots", "nosnippet")),
        _authored(
            "snippet-max",
            f"{g}/news/snippet-max",
            head=_meta("name", "robots", "max-snippet:50"),
            headers=(("X-Robots-Tag", "max-snippet:20"),),
        ),
        _authored("snippet-unlimited", f"{t}/news/snippet-unlimited", head=_meta("name", "robots", "max-snippet:-1")),
        _authored("snippet-named-bot", f"{t}/news/snippet-bot", head=_meta("name", "googlebot", "nosnippet")),
        _authored("rights-noai-meta", f"{g}/news/noai-meta", head=_meta("name", "robots", "noai, noimageai")),
        _authored("rights-noai-header", f"{g}/news/noai-header", headers=(("X-Robots-Tag", "noai"),)),
        _authored(
            "rights-signal-header",
            f"{t}/news/signal-header",
            headers=(("Content-Signal", "search=yes, ai-input=no"),),
        ),
        _authored("rights-signal-meta", f"{t}/news/signal-meta", head=_meta("name", "content-signal", "ai-train=no")),
        _authored(
            "rights-tdm",
            f"{g}/news/tdm",
            head=_meta("name", "tdm-reservation", "1"),
            headers=(("tdm-policy", "https://gazette.example/tdm-policy.json"),),
        ),
        _authored(
            "wire-jsonld",
            f"{w}/stories/wire-jsonld",
            head=_ld({"@type": "NewsArticle", "provider": {"@type": "Organization", "name": "Associated Press"}}),
        ),
        _authored("wire-byline", f"{w}/stories/wire-byline", head=_meta("name", "author", "By Reuters")),
        _authored(
            "wire-dateline",
            f"{w}/stories/wire-dateline",
            h1=False,
            before="<p>ELM HARBOR (AP) — The harbor authority opened its new ferry dock on Saturday morning.</p>",
        ),
        _authored(
            "wire-footer",
            f"{w}/stories/wire-footer",
            outside="<footer><p>Copyright 2026 The Associated Press. All rights reserved.</p></footer>",
        ),
        _authored(
            "access-jsonld",
            f"{t}/news/access-jsonld",
            head=_ld({"@type": "NewsArticle", "isAccessibleForFree": False}),
        ),
        _authored(
            "access-haspart",
            f"{t}/news/access-haspart",
            head=_ld(
                {
                    "@type": "NewsArticle",
                    "isAccessibleForFree": "True",
                    "hasPart": {"@type": "WebPageElement", "isAccessibleForFree": "False", "cssSelector": ".locked"},
                }
            ),
        ),
        _authored(
            "access-paywall",
            f"{g}/news/access-paywall",
            outside='<div class="paywall-banner">Support local reporting.</div>',
        ),
        _authored(
            "access-metered",
            f"{g}/news/access-metered",
            outside="<div><p>You have 2 free articles remaining this month.</p></div>",
        ),
        _authored(
            "access-registration",
            f"{t}/news/access-registration",
            outside='<div id="regwall">Create an account.</div>',
        ),
    ]


def _guard() -> list[Page]:
    g = "https://gazette.example"
    menu = "".join(
        f'<p><a href="/section/{i}">{name} and more stories from the valley</a></p>' for i, name in enumerate(_SECTIONS)
    )
    video = replace(
        page("guard-menu-video", f"{g}/video/harbor-fireworks"),
        title="Harbor fireworks video",
        description="Watch the harbor fireworks over Elm Harbor on Saturday night.",
        head=(
            '<meta charset="utf-8"><title>Harbor fireworks video | Example Gazette</title>'
            + _meta("name", "description", "Watch the harbor fireworks over Elm Harbor on Saturday night.")
            + _ld(
                {
                    "@type": "VideoObject",
                    "name": "Harbor fireworks video",
                    "description": "Watch the harbor fireworks over Elm Harbor on Saturday night.",
                }
            )
        ),
        body_html=(
            f'<div class="video-player"><video src="/v/fireworks.mp4"></video></div><div class="menu">{menu}</div>'
        ),
        paragraphs=(),
        canaries={},
    )
    return [
        video,
        _authored("guard-article", f"{g}/news/guard-article"),
        _authored(
            "fault-loop",
            f"{g}/news/fault-loop",
            after=f"<!-- {FAULT_MARKER} loop -->",
        ),
        _authored(
            "fault-crash",
            f"{g}/news/fault-crash",
            after=f"<!-- {FAULT_MARKER} crash -->",
        ),
    ]


def s4_pages() -> list[Page]:
    """Every S4 fixture page, in file order."""
    return [*_dates(), *_fields(), *_rights(), *_guard()]


def s4_page(key: str) -> Page:
    return next(p for p in s4_pages() if p.key == key)
