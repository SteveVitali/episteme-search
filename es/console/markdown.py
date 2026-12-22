"""The docs' Markdown, rendered at build time (spec Part 08 §8.9 "Docs build"; REQ-C6-26; M4b.3, ADR-069).

A deliberately small subset, enough for ``docs/site/`` and ``CHANGELOG.md``, with no dependency: ATX headings ``#`` to
``####`` (each gets an ``id`` from its text, or from a trailing ``{#id}``), paragraphs, ``-`` and ``1.`` lists (one
level; an indented line continues the item; a numbered list resumed after a code block keeps its number), fenced code
blocks, pipe tables (a header, a ``---`` row, then rows), and inline ``code``, ``**strong**``, ``*emphasis*`` and
``[text](target)`` (a target is an absolute path, an anchor or an ``http(s)`` URL; any other is refused). Every
character of the source is escaped; nothing passes through as HTML, so a page carries no script or markup the build
did not write. A construct outside the subset renders as its escaped text.

``render`` returns the HTML, the first heading as the page's title, every link target (for the build's link check)
and every ``id`` (the anchors a link may name).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Final

__all__ = ["Rendered", "render", "slug"]

_HEADING = re.compile(r"^(#{1,4})\s+(.+?)(?:\s+\{#([a-z0-9-]+)\})?\s*$")
_BULLET = re.compile(r"^[-*]\s+(.*)$")
_NUMBER = re.compile(r"^(?P<start>\d+)\.\s+(.*)$")
_FENCE = re.compile(r"^```\s*([A-Za-z0-9_-]*)\s*$")
_TABLE_RULE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_SCHEMES: Final = ("/", "#", "https://", "http://")  # a link to anything else is refused
_INLINE = re.compile(r"`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*")


def slug(text: str) -> str:
    """A heading's anchor: lower case, letters, digits and single hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


@dataclass
class Rendered:
    html: str
    title: str | None = None
    links: list[str] = field(default_factory=list)
    anchors: set[str] = field(default_factory=set)


def _inline(text: str, out: Rendered) -> str:
    parts: list[str] = []
    at = 0
    for match in _INLINE.finditer(text):
        parts.append(html.escape(text[at : match.start()]))
        code, label, target, strong, emphasis = match.groups()
        if code is not None:
            parts.append(f"<code>{html.escape(code)}</code>")
        elif label is not None:
            if not target.startswith(_SCHEMES):
                raise ValueError(f"link {target!r}: only /, #, https:// and http:// targets")
            out.links.append(target)
            parts.append(f'<a href="{html.escape(target, quote=True)}">{_inline(label, out)}</a>')
        elif strong is not None:
            parts.append(f"<strong>{_inline(strong, out)}</strong>")
        else:
            parts.append(f"<em>{_inline(emphasis, out)}</em>")
        at = match.end()
    parts.append(html.escape(text[at:]))
    return "".join(parts)


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _fence(lines: list[str], i: int, lang: str) -> tuple[str, int]:
    end = next((j for j in range(i + 1, len(lines)) if lines[j].strip() == "```"), len(lines))
    css = f' class="language-{lang}"' if lang else ""
    return f"<pre><code{css}>{html.escape(chr(10).join(lines[i + 1 : end]))}</code></pre>", end + 1


def _table(lines: list[str], i: int, out: Rendered) -> tuple[str, int]:
    head = "".join(f"<th>{_inline(c, out)}</th>" for c in _cells(lines[i]))
    rows: list[str] = []
    i += 2
    while i < len(lines) and lines[i].strip().startswith("|"):
        rows.append("<tr>" + "".join(f"<td>{_inline(c, out)}</td>" for c in _cells(lines[i])) + "</tr>")
        i += 1
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>", i


def _list(lines: list[str], i: int, out: Rendered) -> tuple[str, int]:
    pattern = _BULLET if _BULLET.match(lines[i].strip()) else _NUMBER
    tag = "ul" if pattern is _BULLET else "ol"
    items: list[str] = []
    first = pattern.match(lines[i].strip())
    start = int(first.group("start")) if first and pattern is _NUMBER else 1
    while i < len(lines):
        current = lines[i]
        found = pattern.match(current.strip())
        if found and not current.startswith(" "):
            items.append(found.groups()[-1])
        elif current.startswith("  ") and current.strip() and items:
            items[-1] += " " + current.strip()
        else:
            break
        i += 1
    opening = f'<ol start="{start}">' if start != 1 else f"<{tag}>"  # a list resumed after a code block
    return opening + "".join(f"<li>{_inline(t, out)}</li>" for t in items) + f"</{tag}>", i


def _heading(match: re.Match[str], out: Rendered) -> str:
    level, text = len(match.group(1)), match.group(2)
    anchor = match.group(3) or slug(text)
    if anchor in out.anchors:
        raise ValueError(f"heading anchor {anchor!r} appears twice")
    out.anchors.add(anchor)
    if out.title is None:
        out.title = text
    return f'<h{level} id="{anchor}">{_inline(text, out)}</h{level}>'


def render(source: str) -> Rendered:
    out = Rendered("")
    lines = source.splitlines()
    blocks: list[str] = []
    paragraph: list[str] = []
    i = 0
    while i < len(lines):
        line, stripped = lines[i], lines[i].strip()
        fence, heading = _FENCE.match(stripped), _HEADING.match(stripped)
        table = stripped.startswith("|") and i + 1 < len(lines) and _TABLE_RULE.match(lines[i + 1].strip())
        item = (_BULLET.match(stripped) or _NUMBER.match(stripped)) and not line.startswith(" ")
        if paragraph and (not stripped or fence or heading or table or item):
            blocks.append(f"<p>{_inline(' '.join(paragraph), out)}</p>")
            paragraph = []
        if not stripped:
            i += 1
        elif fence:
            block, i = _fence(lines, i, fence.group(1))
            blocks.append(block)
        elif heading:
            blocks.append(_heading(heading, out))
            i += 1
        elif table:
            block, i = _table(lines, i, out)
            blocks.append(block)
        elif item:
            block, i = _list(lines, i, out)
            blocks.append(block)
        else:
            paragraph.append(stripped)
            i += 1
    if paragraph:
        blocks.append(f"<p>{_inline(' '.join(paragraph), out)}</p>")
    out.html = "\n".join(blocks)
    return out
