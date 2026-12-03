"""The synthetic pages of M0.7's fixtures (spec §11.4.4 "Synthetic WARC"; contract deliverable 6): identity cases (a
``rel=canonical`` that differs from the fetched URL, a cross-domain canonical, an AMP page, tracking parameters, a
root canonical) and the dedup cases (a mirror, a reprint with comments, a trimmed wire copy, two originals sharing a
long quote, one wire story on three domains, one AP story on three stations, menu pages, one outlet's template pages,
a rewritten copy for a review pair, and one recapture per class).

Every page is authored here over the test registry's reserved hosts (I-6). The prose comes from an invented lexicon of
syllable words seeded by a story key, joined by a few English function words, so two different stories share almost
no 5-word shingle (M0.5's smaller vocabulary repeats whole sentences across stories, which would make unrelated
fixtures near duplicates). M0.5's generator writes the pages into ``tests/fixtures/warc/dedup.warc.gz`` byte for byte.
Expected values live in the tests, which read the pages by key (``dedup_page``).
"""

from __future__ import annotations

import html
import random
from dataclasses import replace
from functools import cache

from tests.support.warcgen import DATE, Page, page

__all__ = ["LATER_DATE", "OLDER_DATE", "dedup_page", "dedup_pages", "prose", "sentences"]

LATER_DATE = "2026-02-01T06:00:00Z"  # synthetic capture time of the later recaptures (not an observation date)
OLDER_DATE = "2026-01-20T08:00:00Z"  # synthetic capture time of the backfilled older capture

_SYLLABLES = (
    "bra", "cor", "dun", "fel", "gri", "hol", "jen", "kav", "lom", "mur", "nel", "pas", "quin", "ros", "sal", "tev",
    "vor", "wil", "yan", "zel", "ard", "bel", "cas", "dor", "eth", "fim", "gol", "hes", "ivo", "jal", "ket", "lun",
)  # fmt: skip
_GLUE = ("the", "of", "and", "near", "for", "with", "after", "before", "under", "over", "from", "beside")


@cache
def _lexicon() -> tuple[str, ...]:
    rng = random.Random("dedup-lexicon")  # noqa: S311 -- fixture text, not a secret
    words = {"".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(2, 3))) for _ in range(6000)}
    return tuple(sorted(words))


def sentences(key: str, count: int) -> list[str]:
    """``count`` invented sentences of 12 to 16 words, seeded by ``key``."""
    rng = random.Random(f"dedup:{key}")  # noqa: S311 -- fixture text, not a secret
    lexicon = _lexicon()
    out = []
    for _ in range(count):
        words = []
        for i in range(rng.randint(12, 16)):
            words.append(rng.choice(_GLUE) if i % 3 == 1 else rng.choice(lexicon))
        words[0] = words[0].capitalize()
        out.append(" ".join(words) + ".")
    return out


def prose(key: str, count: int) -> list[str]:
    """``sentences(key, count)`` as paragraphs of three sentences."""
    s = sentences(key, count)
    return [" ".join(s[i : i + 3]) for i in range(0, len(s), 3)]


def _article(
    key: str,
    url: str,
    paragraphs: list[str],
    *,
    title: str | None = None,
    head: str = "",
    warc_date: str = DATE,
) -> Page:
    """An article page whose description is its body's first sentence (the guard's lede check passes)."""
    base = page(key, url)
    heading = title or f"Story {key.replace('-', ' ')}"
    lede = paragraphs[0].split(". ")[0].rstrip(".") + "."
    head_html = (
        f'<meta charset="utf-8"><title>{html.escape(heading)}</title>'
        f'<meta name="description" content="{html.escape(lede)}">{head}'
    )
    body = "".join(f"<p>{html.escape(p, quote=False)}</p>" for p in paragraphs)
    return replace(
        base,
        title=heading,
        description=lede,
        paragraphs=tuple(paragraphs),
        canaries={},
        head=head_html,
        body_html=f"<article><h1>{html.escape(heading)}</h1>{body}</article>",
        warc_date=warc_date,
    )


def _canonical(href: str) -> str:
    return f'<link rel="canonical" href="{html.escape(href)}">'


def _identity() -> list[Page]:
    vote = prose("council-vote", 6)
    return [
        # A canonical on the same registrable domain that differs from the fetched URL (www., a tracking parameter).
        _article(
            "canon-adopt",
            "https://gazette.example/news/council-vote?utm_source=feed&id=4",
            vote,
            head=_canonical("https://www.gazette.example/news/council-vote?id=4"),
        ),
        # The same article fetched under another tracking parameter: the same identity, one row.
        _article(
            "canon-adopt-variant",
            "https://gazette.example/news/council-vote?id=4&fbclid=fixture7",
            vote,
            head=_canonical("https://www.gazette.example/news/council-vote?id=4"),
        ),
        # An AMP rendition on the outlet's own domain names the same canonical: adopted.
        _article(
            "canon-amp",
            "https://gazette.example/amp/news/council-vote",
            vote,
            head=_canonical("https://www.gazette.example/news/council-vote?id=4"),
        ),
        # A canonical on another outlet's domain: a syndicates_from hint, never a merge.
        _article(
            "canon-cross",
            "https://tribune.test/wire/ferry-strike?utm_medium=social",
            prose("ferry-strike", 6),
            head=_canonical("https://wire-desk.example/stories/ferry-strike"),
        ),
        # An AMP page off any AMP cache naming another domain's URL: a hint, never adopted.
        _article(
            "canon-amp-cross",
            "https://amp.tribune.test/a/park-plan",
            prose("park-plan", 6),
            head=_canonical("https://gazette.example/news/park-plan"),
        ),
        # A canonical that is the section root: refused.
        _article(
            "canon-root",
            "https://gazette.example/news/school-board",
            prose("school-board", 6),
            head=_canonical("https://gazette.example/news/"),
        ),
    ]


def _menu(key: str, url: str, title: str, description: str, names: tuple[str, ...]) -> Page:
    links = "".join(
        f'<p><a href="/section/{i}">{name} and more stories from the valley</a></p>' for i, name in enumerate(names)
    )
    base = page(key, url)
    return replace(
        base,
        title=title,
        description=description,
        paragraphs=(),
        canaries={},
        head=(
            f'<meta charset="utf-8"><title>{html.escape(title)}</title>'
            f'<meta name="description" content="{html.escape(description)}">'
        ),
        body_html=f'<div class="menu">{links}</div>',
    )


_SECTIONS = (
    "Local news", "Town council", "Schools", "Weather", "Harbor", "Sports", "Arts and culture", "Obituaries",
    "Opinion", "Business", "Transit", "Parks", "Community calendar", "Contact the newsroom",
)  # fmt: skip


def _dedup() -> list[Page]:
    wire = prose("wire-story", 12)
    ap = prose("ap-story", 15)
    mirror = prose("mirror-story", 10)
    reprint = prose("reprint-story", 12)
    trim_source = sentences("trim-story", 15)
    review = sentences("review-story", 12)
    quote = _quoted_paragraphs("shared-statement", 6)
    template = prose("tribune-template", 6)
    g, t, w = "https://gazette.example", "https://tribune.test", "https://wire-desk.example"
    return [
        # One wire story on three domains: two identical copies (rung 1) and one with a dateline (rung 2).
        _article("wire-1", f"{w}/stories/valley-bridge", wire, title="Valley bridge reopens"),
        _article("wire-2", f"{g}/news/valley-bridge", wire, title="Valley bridge reopens"),
        _article(
            "wire-3",
            f"{t}/world/valley-bridge",
            [f"KAVLOM (Wire) — {wire[0]}", *wire[1:]],
            title="Valley bridge reopens",
        ),
        # One AP story on three stations, each with its own credit line.
        *[
            _article(
                f"ap-{i}",
                f"https://{host}/news/ap-ferry-vote",
                [*ap, f"Reported for {name} listeners."],
                title="Ferry fares vote",
            )
            for i, (host, name) in enumerate(
                (
                    ("capitol-bulletin.test", "Bulletin"),
                    ("licensed-ledger.test", "Ledger"),
                    ("reserved-signal.example", "Signal"),
                ),
                start=1,
            )
        ],
        # A mirror: the same article on another domain (rung 1).
        _article("mirror-original", f"{g}/news/lantern-walk", mirror, title="Lantern walk"),
        _article("mirror-copy", "https://conflicting-lines.test/mirror/lantern-walk", mirror, title="Lantern walk"),
        # A reprint with readers' comments appended: contained in the original's copy, not resembling it.
        _article("reprint-original", f"{g}/news/harbor-lights", reprint),
        _article(
            "reprint-comments",
            f"{t}/reprints/harbor-lights",
            [*reprint, "Comments from readers follow.", *prose("reprint-comments", 9)],
        ),
        # A wire story and a copy trimmed to its first nine sentences.
        _article("trim-original", f"{w}/stories/ferry-schedule", _paragraphs(trim_source)),
        _article("trim-copy", "https://capitol-bulletin.test/news/ferry-schedule", _paragraphs(trim_source[:9])),
        # Two originals sharing a long quoted statement, each with its own reporting.
        _article(
            "quote-a",
            f"{g}/news/statement-response",
            [*prose("quote-a", 2), *(f"“{p}”" for p in quote)],
        ),
        _article(
            "quote-b",
            f"{t}/news/statement-reaction",
            [*prose("quote-b", 2), *(f'"{p}"' for p in quote)],
        ),
        # A rewritten copy: two thirds of the original kept, the rest new (a review pair, never linked).
        _article("review-original", f"{g}/news/library-hours", _paragraphs(review)),
        _article(
            "review-rewrite",
            "https://licensed-ledger.test/news/library-hours",
            _paragraphs([*review[:8], *sentences("review-new", 5)]),
        ),
        # Menu pages (the guard fails them; they are sketched on title plus description).
        _menu(
            "menu-sections", f"{g}/sections", "Sections | Example Gazette", "Every section of the gazette.", _SECTIONS
        ),
        _menu("menu-topics", f"{g}/topics", "Topics | Example Gazette", "Browse the topics we cover.", _SECTIONS),
        # One outlet's template pages: distinct stories inside the same long site template.
        *[
            _article(f"template-{i}", f"{t}/local/story-{i}", [*prose(f"template-story-{i}", 6), *template])
            for i in range(1, 4)
        ],
    ]


def _quoted_paragraphs(key: str, count: int, limit: int = 580) -> list[str]:
    """``count`` paragraphs of whole sentences, each under ``limit`` characters (a quoted span is at most 600)."""
    pool = sentences(key, count * 10)
    out: list[str] = []
    for _ in range(count):
        paragraph = pool.pop(0)
        while len(f"{paragraph} {pool[0]}") < limit:
            paragraph = f"{paragraph} {pool.pop(0)}"
        out.append(paragraph)
    return out


def _paragraphs(s: list[str]) -> list[str]:
    return [" ".join(s[i : i + 3]) for i in range(0, len(s), 3)]


def _recaptures() -> list[Page]:
    url = "https://gazette.example/news/pool-hours"
    title = "Pool hours change"
    base = prose("recapture-story", 12)
    cosmetic = [*base, "This story was corrected."]
    material = [*base[:2], *prose("recapture-rewrite", 9)]
    return [
        _article("recapture-base", url, base, title=title),
        _article("recapture-identical", url, base, title=title, warc_date=LATER_DATE),
        _article("recapture-cosmetic", url, cosmetic, title=title, warc_date=LATER_DATE),
        _article("recapture-material", url, material, title=title, warc_date=LATER_DATE),
        _article("recapture-older", url, material, title=title, warc_date=OLDER_DATE),
    ]


def dedup_pages() -> list[Page]:
    """Every M0.7 fixture page, in file order."""
    return [*_identity(), *_dedup(), *_recaptures()]


def dedup_page(key: str) -> Page:
    return next(p for p in dedup_pages() if p.key == key)
