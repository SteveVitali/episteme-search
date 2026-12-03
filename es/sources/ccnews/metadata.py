"""Metadata and named clocks (spec Part 04 §4.7; Part 02 §2.7; REQ-A1-03, REQ-A3-25, REQ-C3-10).

Field precedence is ported from Episteme-r2's ``extraction/MetadataExtractor.scala`` at the commit HUMAN-H21 pins
(the JSON-LD article object, its type set, the ``meta`` selectors, the date parser that reads an offset without its
colon), with this service's additions from §4.7: two named-meta date rungs, the 24-hour skip, the URL and crawl rungs,
the ``naive`` flag, the title, byline, section and description rules. The first present source wins.

Clocks: ``published_at`` is the window date and is never null (the crawl date is the last rung); ``crawled_at`` is the
record's WARC-Date (Common Crawl's clock); ``modified_at`` may be null. HTTP ``Last-Modified``, bylines, ``time``
elements, text heuristics and trafilatura's metadata are never read for a date. Nothing here reads the wall clock.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

from es.sources.ccnews.page import ParsedPage, clean
from es.sources.ccnews.records import MAX_SECTION_CHARS, SKIP_AFTER_CRAWL

__all__ = [
    "ARTICLE_TYPES",
    "MAX_AUTHORS",
    "MAX_AUTHOR_CHARS",
    "MAX_DESCRIPTION_CHARS",
    "MAX_TITLE_CHARS",
    "SKIP_AFTER_CRAWL",
    "Metadata",
    "PageDate",
    "parse_date",
    "read_metadata",
]

# schema.org Article and its news subtypes, and the live blog (Episteme-r2's classification rules, the `article` and
# `live_blog` rows of `jsonld_content_types`); `webpage` only when no article-family object exists.
ARTICLE_TYPES = frozenset(
    (
        "newsarticle", "article", "reportagenewsarticle", "analysisnewsarticle", "opinionnewsarticle",
        "reviewnewsarticle", "backgroundnewsarticle", "askpublicnewsarticle", "satiricalarticle",
        "advertisercontentarticle", "blogposting", "report", "liveblogposting",
    )
)  # fmt: skip
MAX_TITLE_CHARS = 300
MAX_DESCRIPTION_CHARS = 300
MAX_AUTHORS = 10
MAX_AUTHOR_CHARS = 100
MAX_EVIDENCE_VALUE_CHARS = 64

_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}|\d{8}")
# A calendar date and a time, with an optional offset: the forms the port reads, plus §4.7's zone-less date-time.
# Week dates, ordinal dates and the other forms ``fromisoformat`` also accepts are not page dates.
_DATE_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:?\d{2})?", re.IGNORECASE)
_URL_DATES = (
    re.compile(r"/(\d{4})/(\d{2})/(\d{2})/"),
    re.compile(r"/(\d{4})-(\d{2})-(\d{2})(?!\d)"),
    re.compile(r"/(\d{4})(\d{2})(\d{2})/"),
)
# A <title> suffix: a separator, then the site name, at the end.
_TITLE_SEPARATORS = (" | ", " - ", " – ", " — ", " · ", " :: ", " : ", " / ")  # noqa: RUF001
_SLUG = re.compile(r"[^a-z0-9]+")
_LANG = re.compile(r"[a-z]{2,3}")


@dataclass(frozen=True, slots=True)
class PageDate:
    """The window date: its value (UTC), basis (``metadata``, ``url`` or ``crawl``), the evidence (the rung and the
    value as read) and whether a date-time without a zone was read as UTC (``naive``)."""

    at: datetime
    basis: str
    evidence: str
    naive: bool = False


@dataclass(frozen=True, slots=True)
class Metadata:
    """The head parser's fields, and the declared values the detectors and the guard read."""

    title: str | None
    authors: tuple[str, ...]
    section: str | None
    description: str | None
    full_description: str | None  # the winning description before the 300-character cut (the guard's lede input)
    published: PageDate
    modified_at: datetime | None
    language: str
    canonical_url: str | None
    bylines: tuple[str, ...]  # the winning byline source's names before the §2.7 filter (wire detection reads them)
    providers: tuple[str, ...]
    accessible_for_free: bool | None
    paywalled_part: bool


def parse_date(raw: str) -> tuple[datetime, bool] | None:
    """An ISO 8601 date or date-time as UTC, and whether it was naive. A zoned value converts to UTC; a date alone is
    midnight UTC (not naive); a date-time without a zone is read as UTC and flagged naive. Unparseable: None."""
    text = raw.strip()
    try:
        if _DATE_ONLY.fullmatch(text):
            day = date.fromisoformat(text)
            return datetime(day.year, day.month, day.day, tzinfo=UTC), False
        if not _DATE_TIME.fullmatch(text):
            return None
        value = datetime.fromisoformat(text)
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC), True
        return value.astimezone(UTC), False
    except ValueError, OverflowError:  # out of range once converted (0001-01-01T00:00+05:00): the next rung
        return None


class _Page:
    """The JSON-LD article object and ``meta`` readers of Episteme's extractor."""

    def __init__(self, page: ParsedPage) -> None:
        self.page = page
        objects = page.jsonld
        self.article = next((o for o in objects if _types(o) & ARTICLE_TYPES), None) or next(
            (o for o in objects if "webpage" in _types(o)), None
        )

    def ld(self, key: str) -> str | None:
        return clean(self.article.get(key)) if self.article is not None else None

    def ld_section(self) -> str | None:
        if self.article is None:
            return None
        value = self.article.get("articleSection")
        if isinstance(value, list):
            value = next((v for v in value if isinstance(v, str)), None)
        return clean(value)

    def ld_names(self, key: str) -> list[str]:
        return _names(self.article.get(key)) if self.article is not None else []


def _strings(value: Any) -> list[str]:
    """The string leaves of a JSON-LD value: a string, an array, or an object's ``@id``/``name``/``identifier``/
    ``sameAs``/``url``."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    if isinstance(value, dict):
        return [s for key in ("@id", "name", "identifier", "sameAs", "url") for s in _strings(value.get(key))]
    return []


def _types(obj: dict[str, Any]) -> set[str]:
    return {t.lower() for t in _strings(obj.get("@type"))}


def _names(value: Any) -> list[str]:
    """An ``author`` (or organisation) value: an object ``{name}``, a bare string, or an array of either."""
    if isinstance(value, list):
        return [n for item in value for n in _names(item)]
    if isinstance(value, str):
        name: Any = value
    elif isinstance(value, dict):
        name = value.get("name")
    else:
        return []
    return [name.strip()] if isinstance(name, str) and name.strip() else []


def _free(obj: Any) -> bool | None:
    """``isAccessibleForFree`` as a boolean or a ``true``/``false`` string."""
    if not isinstance(obj, dict):
        return None
    value = obj.get("isAccessibleForFree")
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _cut(text: str, limit: int) -> str:
    """``text`` cut at a word boundary to at most ``limit`` characters (hard cut when one word is longer)."""
    if len(text) <= limit:
        return text
    head = text[: limit + 1]
    space = head.rfind(" ")
    return (head[:space] if space > 0 else text[:limit]).rstrip()


def _strip_site_name(title: str, site_name: str | None) -> str:
    if not site_name:
        return title
    for separator in _TITLE_SEPARATORS:
        suffix = separator + site_name
        if title.lower().endswith(suffix.lower()) and len(title) > len(suffix):
            return title[: -len(suffix)].strip()
    return title


def _title(p: _Page) -> str | None:
    dom = p.page.title
    for value in (p.ld("headline"), p.page.meta("property", "og:title")):
        if value:
            return value[:MAX_TITLE_CHARS]
    if dom:
        return _strip_site_name(dom, p.page.meta("property", "og:site_name"))[:MAX_TITLE_CHARS]
    return None


def _is_name(value: str) -> bool:
    """§2.7: a byline is a name only; a value with ``@`` or ``http``, or of digits only, is dropped."""
    lowered = value.lower()
    return "@" not in lowered and "http" not in lowered and not value.replace(" ", "").isdigit()


def _bylines(p: _Page) -> tuple[list[str], tuple[str, ...]]:
    """The first source with a name: its raw names (the detector's input) and the stored, filtered names."""
    sources = (
        p.ld_names("author"),
        p.page.meta_all("property", "article:author"),
        p.page.meta_all("name", "author"),
    )
    for names in sources:
        kept = [n for n in names if _is_name(n) and len(n) <= MAX_AUTHOR_CHARS]
        if kept:
            unique = tuple(dict.fromkeys(kept))[:MAX_AUTHORS]
            return names, unique
    first = next((names for names in sources if names), [])
    return first, ()


def _section(p: _Page) -> str | None:
    raw = p.ld_section() or p.page.meta("property", "article:section")
    slug = _SLUG.sub("-", raw.lower()).strip("-")[:MAX_SECTION_CHARS].rstrip("-") if raw else ""
    return slug or None


def _description(p: _Page) -> str | None:
    """Never from the body: JSON-LD, then OpenGraph, then the ``description`` meta."""
    return p.ld("description") or p.page.meta("property", "og:description") or p.page.meta("name", "description")


def _evidence(rung: str, raw: str) -> str:
    return f"{rung}={raw.strip()[:MAX_EVIDENCE_VALUE_CHARS]}"


def _url_date(url: str) -> tuple[datetime, str] | None:
    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    for pattern in _URL_DATES:
        for match in pattern.finditer(path):
            try:
                day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                continue
            return datetime(day.year, day.month, day.day, tzinfo=UTC), match.group(0)
    return None


def _metadata_rungs(p: _Page) -> Iterable[tuple[str, str | None]]:
    yield "jsonld:datePublished", p.ld("datePublished")
    yield "meta:article:published_time", p.page.meta("property", "article:published_time")
    yield "meta:itemprop=datePublished", p.page.meta("itemprop", "datePublished")
    yield "meta:pubdate", p.page.meta("name", "pubdate")
    yield "meta:parsely-pub-date", p.page.meta("name", "parsely-pub-date")
    yield "meta:sailthru.date", p.page.meta("name", "sailthru.date")


def _published(p: _Page, url: str, crawled_at: datetime) -> PageDate:
    """The rungs in order; a value more than 24 h after ``crawled_at`` is skipped and the next rung tried."""
    latest = crawled_at + SKIP_AFTER_CRAWL
    for rung, raw in _metadata_rungs(p):
        parsed = parse_date(raw) if raw else None
        if parsed is not None and parsed[0] <= latest:
            return PageDate(parsed[0], "metadata", _evidence(rung, raw or ""), parsed[1])
    found = _url_date(url)
    if found is not None and found[0] <= latest:
        return PageDate(found[0], "url", _evidence("url", found[1]))
    return PageDate(crawled_at, "crawl", "crawl:warc-date")


def _modified(p: _Page) -> datetime | None:
    for raw in (
        p.ld("dateModified"),
        p.page.meta("property", "article:modified_time"),
        p.page.meta("itemprop", "dateModified"),
    ):
        parsed = parse_date(raw) if raw else None
        if parsed is not None:
            return parsed[0]
    return None


def _language(p: _Page) -> str:
    """The declared language's primary subtag (``<html lang>``, then JSON-LD ``inLanguage``); ``und`` without one.
    Admission decides English from the text (§4.5); this is the page's declaration."""
    for declared in (p.page.html_lang, p.ld("inLanguage")):
        primary = (declared or "").split("-")[0].split("_")[0].strip().lower()
        if _LANG.fullmatch(primary):
            return primary
    return "und"


def _canonical(p: _Page, url: str) -> str | None:
    """The page's first ``rel=canonical`` link, made absolute; only http(s). M0.7's rule decides what it means."""
    for href in p.page.canonical_hrefs:
        try:
            absolute = urljoin(url, href)
            scheme = urlsplit(absolute).scheme.lower()
        except ValueError:
            continue
        if scheme in ("http", "https") and len(absolute) <= 2048:
            return absolute
    return None


def read_metadata(page: ParsedPage, url: str, crawled_at: datetime) -> Metadata:
    """Every §4.7 field of one page captured at ``crawled_at`` (the record's WARC-Date, aware UTC)."""
    if crawled_at.tzinfo is None:
        raise ValueError("crawled_at must be timezone-aware")
    p = _Page(page)
    raw_bylines, authors = _bylines(p)
    description = _description(p)
    providers = [n for key in ("sourceOrganization", "provider", "copyrightHolder") for n in p.ld_names(key)]
    has_part = p.article.get("hasPart") if p.article is not None else None
    parts = has_part if isinstance(has_part, list) else [has_part]
    return Metadata(
        title=_title(p),
        authors=authors,
        section=_section(p),
        description=_cut(description, MAX_DESCRIPTION_CHARS) if description else None,
        full_description=description,
        published=_published(p, url, crawled_at),
        modified_at=_modified(p),
        language=_language(p),
        canonical_url=_canonical(p, url),
        bylines=tuple(raw_bylines),
        providers=tuple(providers),
        accessible_for_free=_free(p.article),
        paywalled_part=any(_free(part) is False for part in parts),
    )
