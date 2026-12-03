"""S4's one parse of a captured page (spec Part 04 §4.6, §4.7, §4.10).

The payload is parsed once, by trafilatura's own loader (``load_html``: its encoding detection and its lxml parser),
and every reader works on that tree: the head parser (``metadata``), the detector feed, the quality guard, and last
the body extractor, which cleans a copy. The readers follow the selection idiom of Episteme-r2's jsoup code at the
commit HUMAN-H21 pins (``MetadataExtractor.scala``, ``ContentQualityGuard.scala``, ``AccessRouting.scala``): a
``meta`` attribute value matches case-insensitively, element text skips script and style and separates block
elements by a space, and every JSON-LD object of the page is read (array members and ``@graph`` members included).
Nothing here fetches anything; a URL on the page is only read as a string.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from lxml.html import HtmlElement
from trafilatura.utils import load_html

__all__ = ["ParsedPage", "clean", "parse_page", "text_of"]

# Elements whose content is not text (jsoup's data nodes), and the block elements whose text jsoup separates.
_SKIPPED = frozenset(("script", "style", "template"))
_BLOCKS = frozenset(
    (
        "address", "article", "aside", "blockquote", "br", "dd", "details", "div", "dl", "dt", "figcaption", "figure",
        "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
        "section", "summary", "table", "td", "th", "tr", "ul", "title", "body", "head", "html",
    )
)  # fmt: skip
_WHITESPACE = re.compile(r"\s+")
_SURROGATE = re.compile("[\ud800-\udfff]")  # a lone surrogate (JSON's "\\ud800") cannot be encoded


def clean(value: object) -> str | None:
    """A string with its whitespace collapsed and trimmed; None when empty or not a string."""
    if not isinstance(value, str):
        return None
    text = _SURROGATE.sub("\ufffd", _WHITESPACE.sub(" ", value)).strip()
    return text or None


def _pieces(element: HtmlElement) -> Iterator[str]:
    tag = element.tag if isinstance(element.tag, str) else None  # comments and processing instructions: no text
    if tag is not None and tag.lower() not in _SKIPPED:
        block = tag.lower() in _BLOCKS
        if block:
            yield " "
        if element.text:
            yield element.text
        for child in element:
            yield from _pieces(child)
        if block:
            yield " "
    if element.tail:
        yield element.tail


def text_of(element: HtmlElement) -> str:
    """The element's text, whitespace collapsed (the tail after the element is not part of it)."""
    pieces = list(_pieces(element))
    if element.tail:
        pieces.pop()
    return _WHITESPACE.sub(" ", "".join(pieces)).strip()


def _flatten(value: Any) -> list[dict[str, Any]]:
    """A JSON-LD block's objects: each array member, recursively, and an object with its ``@graph`` members."""
    if isinstance(value, list):
        return [obj for item in value for obj in _flatten(item)]
    if not isinstance(value, dict):
        return []
    graph = value.get("@graph")
    return [value, *(g for g in graph if isinstance(g, dict))] if isinstance(graph, list) else [value]


@dataclass(frozen=True)
class ParsedPage:
    """A parsed page and the views its readers share."""

    tree: HtmlElement

    @cached_property
    def jsonld(self) -> tuple[dict[str, Any], ...]:
        objects: list[dict[str, Any]] = []
        for script in self.tree.iter("script"):
            if (script.get("type") or "").strip().lower() != "application/ld+json":
                continue
            try:
                objects += _flatten(json.loads(script.text or ""))
            except ValueError:
                continue
        return tuple(objects)

    @cached_property
    def _metas(self) -> tuple[dict[str, str], ...]:
        return tuple({k.lower(): v for k, v in meta.attrib.items()} for meta in self.tree.iter("meta"))

    def meta_all(self, attribute: str, value: str) -> list[str]:
        """The cleaned non-empty ``content`` of every ``<meta attribute=value>``, in document order."""
        wanted = value.lower()
        return [
            content
            for meta in self._metas
            if (meta.get(attribute) or "").strip().lower() == wanted and (content := clean(meta.get("content")))
        ]

    def meta(self, attribute: str, value: str) -> str | None:
        found = self.meta_all(attribute, value)
        return found[0] if found else None

    @cached_property
    def named_metas(self) -> tuple[tuple[str, str], ...]:
        """Every ``<meta name content>`` pair (the rights-signal parsers' input)."""
        return tuple(
            (meta["name"], meta.get("content") or "") for meta in self._metas if (meta.get("name") or "").strip()
        )

    @cached_property
    def title(self) -> str | None:
        element = next(self.tree.iter("title"), None)
        return clean(text_of(element)) if element is not None else None

    @cached_property
    def html_lang(self) -> str | None:
        root = self.tree.getroottree().getroot()
        return clean(root.get("lang")) if root is not None else None

    @cached_property
    def canonical_hrefs(self) -> tuple[str, ...]:
        return tuple(
            href
            for link in self.tree.iter("link")
            if "canonical" in (link.get("rel") or "").lower().split() and (href := clean(link.get("href")))
        )

    @cached_property
    def anchor_texts(self) -> frozenset[str]:
        """The lower-cased, whitespace-normalized text of every link."""
        return frozenset(t for a in self.tree.iter("a") if (t := text_of(a).lower()))

    @cached_property
    def dom_attributes(self) -> tuple[str, ...]:
        """Every ``class`` and ``id`` attribute value (the access markers' input)."""
        return tuple(
            value
            for element in self.tree.iter()
            if isinstance(element.tag, str)
            for name in ("class", "id")
            if (value := element.get(name))
        )

    @cached_property
    def visible_text(self) -> str:
        return text_of(self.tree)

    @cached_property
    def footer_text(self) -> str | None:
        return clean(" ".join(text_of(footer) for footer in self.tree.iter("footer")))

    def elements_with_token(self, pattern: re.Pattern[str]) -> list[HtmlElement]:
        """Elements whose ``class`` or ``id`` matches ``pattern`` (jsoup's ``[class~=re], [id~=re]``)."""
        return [
            element
            for element in self.tree.iter()
            if isinstance(element.tag, str)
            and any(pattern.search(element.get(name) or "") for name in ("class", "id") if element.get(name))
        ]


def parse_page(payload: bytes | str) -> ParsedPage | None:
    """The page's tree, or None when the payload is not HTML that lxml can parse."""
    tree = load_html(payload)
    return ParsedPage(tree) if tree is not None else None
