"""The ``content`` text of a tool result: one deterministic block rendered from the ``/v1`` body (Part 07 §7.11;
REQ-C5-25, REQ-B1-39; ADR-066).

``RENDERERS`` maps each tool to its grammar (M4a.5 fixed the dispatch, ADR-065). A renderer reads only the body the
façade has already checked (its schema and verbatim classes), which is the one projection's output (Part 02 §2.1): the
text holds nothing ``structuredContent`` does not.

The rules of every tool:

- **Notices.** Every notice is one ``Notice [{code}]: {message}`` line after the body, always.
- **Empty lists** say so in their first line.
- **AI output** is labelled, with the model where the body carries one: a summary is ``AI-generated summary
  ({model}): …``; an answer ends ``AI-generated answer ({model}).`` (Part 02 §2.13, Part 06 §6.12).
- **Sanitized strings** (``inline``). Every string a publisher, a user or a model wrote (titles, outlet names,
  authors, sections, summaries, answer sentences, monitor names) and every server string is cleaned the same way:
  control and format characters (Unicode Cc and Cf: line breaks, bidirectional overrides, zero-width marks) and runs
  of whitespace become one space, so a value can never start a line of its own and forge one of the grammar's.
  Then each character Markdown or HTML would read (``\\ ` * _ [ ] < > | ~ &``) is escaped with a backslash, so none in
  a value is interpreted and a value cannot forge the `` | `` separator; so is what Markdown reads at the start of a
  line (``#``, ``=``, ``+``, ``-``, and the mark of ``1.`` or ``1)``), since a value may open one. Titles are cut at
  300 characters first.
- **Server tokens** (``token``): ids, cursors, codes, enum values and model ids are the server's own; one made only
  of letters, digits and ``_ - . ~ =`` is written as it is (a model copies it back), any other is ``inline``.
- **Links** (``link``) are cleaned and keep their form; a character a URL may not carry raw (space, ``<``, ``>``,
  ``"``, `` ` ``, ``|``, ``\\``, ``^``, ``{``, ``}``, ``[``, ``]``) is percent-encoded, which names the same resource
  and cannot open Markdown's ``[text](url)``.
- **No Markdown or HTML is emitted**: the text is the grammar's plain lines.
- **The opt-out label** follows the id of a card whose effective ``ai_input`` is ``deny``.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

__all__ = [
    "FOOTER",
    "OPT_OUT",
    "RENDERERS",
    "TITLE_MAX",
    "Renderer",
    "ai_label",
    "compact_json",
    "inline",
    "link",
    "notice_lines",
    "render",
    "token",
]

Renderer = Callable[[str, Mapping[str, Any]], str]

TITLE_MAX: Final = 300  # §7.11: titles are cut at 300 characters
AUTHORS_SHOWN: Final = 2  # §7.11: `{authors ≤ 2}[ et al.]`
COPIES_SHOWN: Final = 20  # §7.11: get_document lists up to 20 copies
OPT_OUT: Final = "publisher opted out of AI use: no summary or Ask"
FOOTER: Final = "Metadata and links only; article text is never returned. Cite by URL."

_MARKUP: Final = frozenset("\\`*_[]<>|~&")
_URL_UNSAFE: Final = frozenset(' <>"`|\\^{}[]')  # `[` `]`: RFC 3986 holds them raw only in an IP literal
# What Markdown reads at the start of a line (a heading, a list item, a quote, a setext rule): escaped there, since a
# value may open a line of the grammar.
_LINE_START: Final = re.compile(r"^(?:[#=+-]|\d+(?=[.)]))")
_SPACES: Final = re.compile(r"\s+")
_TOKEN: Final = re.compile(r"[A-Za-z0-9_.~=-]+")


# ---- strings ---------------------------------------------------------------------------------------------------------


def _clean(value: object) -> str:
    """Control and format characters and every run of whitespace as one space, trimmed."""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in str(value))
    return _SPACES.sub(" ", text).strip()


def inline(value: object, *, cut: int | None = None) -> str:
    """A string for the text: cleaned, cut to ``cut`` characters, its markup characters escaped."""
    text = _clean(value)
    if cut is not None and len(text) > cut:
        text = text[:cut].rstrip()
    text = "".join(f"\\{c}" if c in _MARKUP else c for c in text)
    found = _LINE_START.match(text)
    if found is None:
        return text
    if found.group().isdigit():  # `1.` or `1)`: escape the mark after the number
        return f"{text[: found.end()]}\\{text[found.end() :]}"
    return f"\\{text}"


def token(value: object) -> str:
    """A server token (an id, cursor, code, enum value or model id): as it is when it is one, else ``inline``."""
    text = str(value)
    return text if _TOKEN.fullmatch(text) else inline(text)


def link(value: object) -> str:
    """A URL for the text: cleaned, with the characters a URL may not carry raw percent-encoded."""
    return "".join(f"%{ord(c):02X}" if c in _URL_UNSAFE else c for c in _clean(value))


def _minute(value: str | None) -> str:
    """``{…, minute}Z``: a wire time to the minute, in UTC."""
    if value is None:
        return "none"
    moment = datetime.fromisoformat(value).astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%MZ")


def _clock(value: str) -> str:
    """``{…, HH:MM}Z``."""
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%H:%MZ")


def _day(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%d")


# ---- the parts every tool shares ------------------------------------------------------------------------------------


def notice_lines(body: Mapping[str, Any]) -> list[str]:
    """One ``Notice`` line per notice, in the body's order."""
    return [f"Notice [{token(n['code'])}]: {inline(n['message'])}" for n in body.get("notices") or ()]


def _summary_line(summary: Mapping[str, Any] | None) -> list[str]:
    if not summary:
        return []
    return [f"AI-generated summary ({token(summary['model'])}): {inline(summary['text'])}"]


def _outlet(card: Mapping[str, Any]) -> str:
    source = card["source"]
    return f"{inline(source['name'])} ({inline(source['domain'])})"


def _card_meta(card: Mapping[str, Any], *extra: str) -> str:
    """``{source.name} ({source.domain}) | {published_at}Z[ | authors][ | section][ | copies]``, then ``extra``."""
    parts = [_outlet(card), _minute(card["published_at"])]
    authors = [inline(a) for a in card.get("authors") or ()]
    if authors:
        parts.append(", ".join(authors[:AUTHORS_SHOWN]) + (" et al." if len(authors) > AUTHORS_SHOWN else ""))
    if card.get("section"):
        parts.append(inline(card["section"]))
    syndication = card.get("syndication")
    if syndication and syndication.get("copy_count", 1) > 1:
        parts.append(f"{syndication['copy_count']} copies")
    return " | ".join([*parts, *extra])


def _id_line(card: Mapping[str, Any]) -> str:
    line = f"id {token(card['document_id'])}"
    if card.get("rights", {}).get("ai_input") == "deny":
        line += f" | {OPT_OUT}"
    return line


def _hit_lines(card: Mapping[str, Any], head: str, *extra: str) -> list[str]:
    """§7.11's block of one card: its head line, then the meta, link, id and summary lines, indented."""
    return [
        head,
        f"   {_card_meta(card, *extra)}",
        f"   {link(card['url'])}",
        f"   {_id_line(card)}",
        *(f"   {line}" for line in _summary_line(card.get("summary"))),
    ]


def _title(card: Mapping[str, Any]) -> str:
    return inline(card["title"], cut=TITLE_MAX)


def _fresh(body: Mapping[str, Any]) -> str:
    freshness = body.get("freshness")
    return f"index fresh to {_minute(freshness['ingested_through'])}" if freshness else "index freshness unknown"


def _more(tool: str, body: Mapping[str, Any], expires_at: str | None = None) -> list[str]:
    page = body.get("page_info") or {}
    if not page.get("has_next_page") or not page.get("end_cursor"):
        return []
    line = f'More: call {tool} again with the same arguments and cursor="{token(page["end_cursor"])}"'
    return [line + (f" (valid until {_clock(expires_at)})." if expires_at else ".")]


def _join(*parts: Sequence[str]) -> str:
    return "\n".join(line for part in parts for line in part)


# ---- the tools -------------------------------------------------------------------------------------------------------


def _hits(tool: str, body: Mapping[str, Any], meta: Mapping[str, Any], mode: str | None) -> str:
    """``search_news`` and ``find_similar_documents``: a similar list has one mode, so it names none (O1)."""
    nodes = [edge["node"] for edge in body["edges"]]
    served = f", {token(mode)}" if mode is not None else ""
    if nodes:
        ranks = f"ranks {nodes[0]['rank']}–{nodes[-1]['rank']}"  # noqa: RUF001 -- §7.11's grammar has the en dash
        head = f"{len(nodes)} of {meta['total_results']} results ({ranks}){served}, {_fresh(body)}."
    else:
        head = f"No results{served}, {_fresh(body)}."
    lines = [line for node in nodes for line in _hit_lines(node, f"{node['rank']}. {_title(node)}")]
    return _join([head], lines, _more(tool, body, meta.get("expires_at")), notice_lines(body), [FOOTER])


def _search(tool: str, body: Mapping[str, Any]) -> str:
    return _hits(tool, body, body["search"], body["search"]["retrieval"])


def _similar(tool: str, body: Mapping[str, Any]) -> str:
    return _hits(tool, body, body["similar"], None)


def _document(tool: str, body: Mapping[str, Any]) -> str:
    """EP-02's document, or EP-03's page of cards for a URL (``get_document`` with ``url``)."""
    if "edges" in body:
        cards = [edge["node"] for edge in body["edges"]]
        blocks = [line for card in cards for line in _hit_lines(card, _title(card))]
        head = [] if cards else ["No indexed document has this URL."]
        return _join(head, blocks, notice_lines(body), [FOOTER])
    document = body["data"]
    modified = [f"modified {_minute(document['modified_at'])}"] if document.get("modified_at") else []
    lines = _hit_lines(document, _title(document), *modified, f"{document['word_count']} words")
    syndication = document.get("syndication") or {}
    copies = [
        f"   {inline(c['source']['name'])} | {link(c['url'])} | id {token(c['document_id'])}"
        for c in (syndication.get("copies") or ())[:COPIES_SHOWN]
    ]
    return _join(lines, copies, notice_lines(body), [FOOTER])


def _summary(_tool: str, body: Mapping[str, Any]) -> str:
    data = body["data"]
    return _join(_summary_line(data["summary"]), [f"id {token(data['document_id'])}"], notice_lines(body))


def _sources(tool: str, body: Mapping[str, Any]) -> str:
    nodes = [edge["node"] for edge in body["edges"]]
    lines = [
        f"{inline(s['name'])} ({inline(s['domain'])}) | {s['document_count']} documents | newest "
        f"{_minute(s.get('newest_published_at'))}"
        for s in nodes
    ]
    return _join(lines or ["No outlets match."], _more(tool, body), notice_lines(body))


def _monitors(tool: str, body: Mapping[str, Any]) -> str:
    lines = []
    for edge in body["edges"]:
        m = edge["node"]
        status = token(m["status"]) + (f" ({token(m['status_reason'])})" if m.get("status_reason") else "")
        last = f"last match {_minute(m['last_match_at'])}" if m.get("last_match_at") else "last match none"
        lines.append(f"{inline(m['name'])} | {status} | {token(m['channel'])} | {last} | id {token(m['monitor_id'])}")
    return _join(lines or ["No monitors."], _more(tool, body), notice_lines(body))


def _matches(tool: str, body: Mapping[str, Any]) -> str:
    """Blocks headed ``matched {…}Z | score {…}``, each with the first lines of a hit: its title, meta and link lines,
    and its id line, which carries the opt-out label every card must (§7.11's rules; ADR-066). No summary line."""
    lines: list[str] = []
    for edge in body["edges"]:
        match = edge["node"]
        score = "n/a" if match.get("score") is None else f"{match['score']:.3f}"
        lines.append(f"matched {_minute(match['matched_at'])} | score {score}")
        lines += [f"   {line}" for line in _hit_lines(match["document"], _title(match["document"]))[:4]]
    cont = f'Continue: call {tool} with cursor="{token(body["resume_after"])}".'
    return _join(lines or ["No new matches."], [cont], notice_lines(body))


def ai_label(data: Mapping[str, Any]) -> str:
    """The AI label of an Ask turn (Part 02 §2.13, Part 06 §6.12; REQ-C4-32's MCP leg), a turn with no call included."""
    model = data.get("model")
    if not data.get("ai_generated") or model is None:
        return "No AI model was called; nothing here is AI-generated."
    if data.get("answer") is None:
        return f"AI model {token(model)} was called; its reply is withheld."
    return f"AI-generated answer ({token(model)})."


def _ask(_tool: str, body: Mapping[str, Any]) -> str:
    """The sentences with ``[k]`` markers, the cited sources in order of first citation, the citation counts and the
    AI label. A partial answer (``low_confidence_partial``) says so; any other refusal is an error (§7.10)."""
    data = body["data"]
    answer = data.get("answer") or {"sentences": []}
    order: dict[str, int] = {}
    sentences = []
    for sentence in answer["sentences"]:
        marks = []
        for citation in sentence["citations"]:
            k = order.setdefault(citation["ref_id"], len(order) + 1)
            marks.append(f"[{k}]")
        sentences.append(f"{inline(sentence['text'])} {''.join(marks)}")
    cards = {d["document_id"]: d for d in data["documents"]}
    sources = [
        f"[{k}] {_title(cards[i])} | {inline(cards[i]['source']['name'])} | {_day(cards[i]['published_at'])} | "
        f"{link(cards[i]['url'])} | {_id_line(cards[i])}"
        for i, k in order.items()
        if i in cards
    ]
    refusal = data.get("refusal")
    partial = [f"Partial answer ({token(refusal['reason'])}): some sentences were withheld."] if refusal else []
    health = data["citation_health"]
    counts = f"citations checked: {health['sentences_checked']}, withheld: {health['sentences_flagged']}"
    return _join([" ".join(sentences)] if sentences else [], partial, sources, [counts, ai_label(data)],
                 notice_lines(body))  # fmt: skip


def _usage(_tool: str, body: Mapping[str, Any]) -> str:
    lines = []
    for quota in body["data"]["quotas"]:
        resets = _minute(quota["resets_at"]) if quota.get("resets_at") else "never"
        lines.append(f"{token(quota['quota'])}: {quota['used']}/{quota['limit']} (resets {resets})")
    return _join(lines, notice_lines(body))


def compact_json(_tool: str, body: Mapping[str, Any]) -> str:
    """The body as deterministic compact JSON: the dispatch's fallback for a tool without a grammar (ADR-065)."""
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


RENDERERS: dict[str, Renderer] = {
    "search_news": _search,
    "get_document": _document,
    "find_similar_documents": _similar,
    "summarize_document": _summary,
    "ask_news": _ask,
    "list_sources": _sources,
    "get_usage": _usage,
    "list_monitors": _monitors,
    "list_monitor_matches": _matches,
}


def render(tool: str, body: Mapping[str, Any]) -> str:
    """The text block of ``tool``'s successful result."""
    return RENDERERS.get(tool, compact_json)(tool, body)
