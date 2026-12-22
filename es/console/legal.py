"""The legal pages, their placeholders and the launch check (spec Part 08 §8.10; Part 02 §2.9, §2.14; REQ-C6-27,
REQ-B2-24, REQ-B2-25, REQ-B2-40; M4b.4, ADR-070).

**Texts.** ``legal/<doc>/<YYYY-MM-DD>.md`` for ``terms``, ``acceptable-use`` and ``privacy``, and ``legal/index.md`` for
``/legal``. A version's name is its file's date, and the file a version names must exist before ``terms publish``
accepts it (``es-admin``). The drafts carry the date they were written; HUMAN-H14 approves them, names each approved
text by its effective date and publishes it with M4b.3's ``terms publish`` (ADR-070).

**Tokens.** The eight placeholders of §8.10 (``PLACEHOLDERS``) are deployment values: HUMAN-H13 supplies them in the
``es-legal`` secret file (a JSON object of the eight, delivered like every secret, Part 09 §9.8), so they never enter
the repository (I-8, K13). A page renders them when they are present and leaves ``{{NAME}}`` when they are not. The
computed tokens are always replaced: ``{{WINDOW_DAYS}}`` from ``search_window()`` (REQ-F2-16), ``{{STORE_TABLE}}`` and
``{{NEVER_STORED}}`` from §8.11's source (``es.config.store_table``), ``{{DMCA_ELEMENTS}}`` from the list the one reply
quotes (``es.shell.legal.DMCA_ELEMENTS``).

**Pages.** ``/legal`` (the index, then each document's state); ``/legal/<doc>``: the version in force, a pending one
announced with its date, or, before any is published, the newest draft marked "not in force"; ``/legal/<doc>/<v>``: one
version; each lists the other versions. ``/legal/transparency`` counts suppressions per basis per quarter, every
count below 10 shown as "fewer than 10" (§2.9, a MAY).

**Production start-up** refuses while the ``es-legal`` file is absent or any value is empty (``require_values``), and
the **launch check** (``python -m es.console.legal launch-check``) fails while a value is missing, a rendered page
still holds ``{{``, or a document has no published version whose file exists: it fails while H13 or H14 is open.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import psycopg
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from es.clock import SYSTEM_CLOCK
from es.config.secrets import SecretFiles, SecretMissingError, database_conninfo
from es.config.settings import Settings, SettingsError
from es.config.store_table import StoreTable, load_store_table
from es.console.markdown import render as markdown
from es.console.pages import error_page, page
from es.shell.legal import DMCA_ELEMENTS
from es.shell.terms import DOCS, Versions

__all__ = [
    "LEGAL_DIR",
    "LEGAL_ROUTES",
    "LEGAL_SECRET",
    "PLACEHOLDERS",
    "LegalTextError",
    "launch_check",
    "load_values",
    "parse_values",
    "render_text",
    "require_values",
    "versions_on_disk",
]

LEGAL_DIR: Final = Path(__file__).resolve().parents[2] / "legal"
LEGAL_SECRET: Final = "es-legal"  # noqa: S105 -- a secret file's name, not a value
PLACEHOLDERS: Final = ("ENTITY_NAME", "DMCA_AGENT", "DMCA_REGISTRATION_DATE", "GOVERNING_LAW", "LEGAL_EMAIL",
                       "PRIVACY_EMAIL", "ABUSE_EMAIL", "MAIL_PROVIDER")  # fmt: skip
TITLES: Final = {"terms": "Terms of Service", "acceptable-use": "Acceptable Use Policy", "privacy": "Privacy Policy"}
SMALL_CELL: Final = 10  # §2.9: cells below 10 are merged into one "fewer than 10"
_VERSION_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
_TOKEN = re.compile(r"\{\{([A-Z_]+)\}\}")
_WINDOW = "SELECT (extract(epoch FROM search_window()) / 86400)::int"


class LegalTextError(ValueError):
    """A malformed ``es-legal`` value, or a text that cannot be rendered."""


# ---------------------------------------------------------------------------------------------------- values


def parse_values(raw: bytes) -> dict[str, str]:
    """The ``es-legal`` file: a JSON object with exactly the eight names, each a non-empty one-line string. The error
    names the keys, never a value."""
    try:
        value = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        raise LegalTextError(f"{LEGAL_SECRET} is not a JSON object") from None
    if not isinstance(value, dict) or set(value) != set(PLACEHOLDERS):
        missing = sorted(set(PLACEHOLDERS) - set(value)) if isinstance(value, dict) else list(PLACEHOLDERS)
        raise LegalTextError(f"{LEGAL_SECRET} holds exactly {', '.join(PLACEHOLDERS)}; missing: {', '.join(missing)}")
    bad = [k for k in PLACEHOLDERS if not isinstance(value[k], str) or not value[k].strip() or "{{" in value[k]
           or not value[k].isprintable()]  # fmt: skip
    if bad:
        raise LegalTextError(f"{LEGAL_SECRET}: {', '.join(bad)} must be non-empty printable text")
    return {k: value[k].strip() for k in PLACEHOLDERS}


def load_values(files: SecretFiles) -> dict[str, str] | None:
    """The values, or ``None`` when the file is absent (the test-mode stand-in never has them: tests pass invented
    values directly)."""
    if files.stand_in:
        return None
    raw = files.optional(LEGAL_SECRET)
    return None if raw is None else parse_values(raw)


def require_values(files: SecretFiles) -> dict[str, str]:
    """Production start-up (§8.10): refused while any value is unset."""
    values = load_values(files)
    if values is None:
        raise SecretMissingError(
            f"secret file {LEGAL_SECRET} is missing: the legal pages' placeholders ({', '.join(PLACEHOLDERS)}) are "
            "supplied at deploy (HUMAN-H13)"
        )
    return values


# ---------------------------------------------------------------------------------------------------- texts


def versions_on_disk(doc: str, directory: Path = LEGAL_DIR) -> list[str]:
    """The versions with a file, newest first."""
    folder = directory / doc
    if doc not in DOCS or not folder.is_dir():
        return []
    return sorted((m.group(1) for p in folder.iterdir() if (m := _VERSION_FILE.match(p.name))), reverse=True)


def _source(doc: str | None, version: str | None, directory: Path) -> str:
    path = directory / "index.md" if doc is None else directory / doc / f"{version}.md"
    return path.read_text(encoding="utf-8")


def _store_markdown(store: StoreTable) -> str:
    def cell(text: str) -> str:
        return text.replace("|", "\\|")

    rows = [f"| {cell(r.store)} | {cell(r.fields)} | {cell(r.kept)} |" for r in store.rows]
    return "\n".join(["| Store | Fields | Kept |", "|---|---|---|", *rows])


def render_text(
    text: str, *, values: Mapping[str, str] | None, window_days: int | None, store: StoreTable | None = None
) -> str:
    """The Markdown with its tokens replaced: computed ones always, the placeholders when ``values`` holds them."""
    store = store or load_store_table()
    computed = {
        "WINDOW_DAYS": "an unknown number of" if window_days is None else str(window_days),
        "STORE_TABLE": _store_markdown(store),
        "NEVER_STORED": store.never_stored,  # it ends with its full stop
        "DMCA_ELEMENTS": "\n".join(f"- {line}" for line in DMCA_ELEMENTS.values()),
    }
    known = computed | dict(values or {})

    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in computed and name not in PLACEHOLDERS:
            raise LegalTextError(f"unknown token {{{{{name}}}}}")
        return known.get(name, match.group(0))

    return _TOKEN.sub(fill, text)


@dataclass(frozen=True, slots=True)
class Listed:
    version: str
    status: str  # "in force", "takes effect <date>", "superseded", "draft, not in force"


def _status(version: str, seen: Versions | None) -> str:
    if seen is not None and version == seen.current:
        return "in force"
    if seen is not None and version == seen.next and seen.next_effective_at is not None:
        return f"takes effect {seen.next_effective_at.date().isoformat()}"
    if seen is not None and seen.current is not None and version < seen.current:
        return "superseded"
    return "draft, not in force"


def listing(doc: str, seen: Versions | None, directory: Path = LEGAL_DIR) -> list[Listed]:
    return [Listed(v, _status(v, seen)) for v in versions_on_disk(doc, directory)]


def shown_version(doc: str, seen: Versions | None, directory: Path = LEGAL_DIR) -> str | None:
    """``/legal/<doc>``: the version in force, else a pending one, else the newest draft."""
    on_disk = versions_on_disk(doc, directory)
    for version in (seen.current, seen.next) if seen is not None else ():
        if version in on_disk:
            return version
    return on_disk[0] if on_disk else None


# ---------------------------------------------------------------------------------------------------- launch check


def launch_check(
    values: Mapping[str, str] | None, published: Mapping[str, Versions | None], window_days: int | None, now: datetime,
    directory: Path = LEGAL_DIR,
) -> list[str]:  # fmt: skip
    """REQ-C6-27: every problem that keeps the pages from launch. Empty: ready."""
    problems = []
    if values is None:
        problems.append(f"placeholders unset: {', '.join(PLACEHOLDERS)} ({LEGAL_SECRET}; HUMAN-H13)")
    if window_days is None:
        problems.append("window_days is unset")
    pages: list[tuple[str, str | None, str | None]] = [("/legal", None, None)]
    for doc in DOCS:
        stored = published.get(doc)
        seen = None if stored is None else stored.at(now)
        version: str | None = None if seen is None else seen.current
        if version is None or version not in versions_on_disk(doc, directory):
            problems.append(f"{doc}: no version in force with a file (HUMAN-H14 publishes the approved texts)")
            version = shown_version(doc, seen, directory)
        if version is not None:
            pages.append((f"/legal/{doc}/{version}", doc, version))
    for path, page_doc, page_version in pages:
        text = render_text(_source(page_doc, page_version, directory), values=values, window_days=window_days)
        if "{{" in text or "}}" in text:
            problems.append(f"{path}: a placeholder remains ({', '.join(sorted(set(_TOKEN.findall(text))))})")
        if re.search(r"\bblurbs?\b", text, re.IGNORECASE):
            problems.append(f"{path}: mentions a publisher blurb while its switch is off (Q-22)")
    return problems


async def _published(conn: psycopg.AsyncConnection[Any]) -> tuple[dict[str, Versions | None], int | None]:
    rows = await (
        await conn.execute("SELECT key, value FROM policy_config WHERE key = ANY (%s)", [list(DOCS.values())])
    ).fetchall()
    by_key = {key: Versions.parse(value) for key, value in rows}
    days = (await (await conn.execute(_WINDOW)).fetchone() or (None,))[0]
    return {doc: by_key.get(key) for doc, key in DOCS.items()}, days


async def _check(settings: Settings, files: SecretFiles) -> list[str]:
    try:
        values = load_values(files)
    except LegalTextError as exc:
        return [str(exc)]
    async with await psycopg.AsyncConnection.connect(database_conninfo(settings, files), autocommit=True) as conn:
        published, days = await _published(conn)
    return launch_check(values, published, days, SYSTEM_CLOCK.now())


# Invented values for the local stack and tests (I-8, K13: never a real one; `.invalid` is reserved, RFC 2606).
INVENTED_VALUES: Final = {
    "ENTITY_NAME": "Example Entity LLC", "DMCA_AGENT": "Agent Example, 1 Example Way, Example City",
    "DMCA_REGISTRATION_DATE": "2000-01-01", "GOVERNING_LAW": "the laws of Example State",
    "LEGAL_EMAIL": "legal@example.invalid", "PRIVACY_EMAIL": "privacy@example.invalid",
    "ABUSE_EMAIL": "abuse@example.invalid", "MAIL_PROVIDER": "Example Mail",
}  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m es.console.legal launch-check``: exit 0 when the pages are ready for launch, 1 with each problem.
    ``local-values`` prints ``INVENTED_VALUES`` as the local stack's ``es-legal`` file (``make local-secrets``)."""
    parser = argparse.ArgumentParser(prog="es.console.legal")
    parser.add_argument("command", choices=("launch-check", "local-values"))
    if parser.parse_args(argv).command == "local-values":
        print(json.dumps(INVENTED_VALUES))
        return 0
    try:
        settings = Settings.from_env()
        problems = asyncio.run(_check(settings, SecretFiles.from_settings(settings)))
    except (SettingsError, psycopg.Error) as exc:
        print(f"launch-check: {exc}", file=sys.stderr)
        return 1
    for problem in problems:
        print(f"launch-check: {problem}", file=sys.stderr)
    print("launch-check: " + ("FAIL" if problems else "ok"), file=sys.stderr)
    return 1 if problems else 0


# ---------------------------------------------------------------------------------------------------- pages


@dataclass(frozen=True, slots=True)
class _Inputs:
    published: dict[str, Versions | None]
    window_days: int | None
    values: Mapping[str, str] | None
    now: datetime


async def _inputs(request: Request) -> _Inputs | None:
    es = request.app.state.es
    console = getattr(es, "console", None)
    if console is None:
        return None
    try:
        async with console.connection() as conn:
            published, days = await _published(conn)
    except psycopg.Error:
        return None
    now = console.clock.now()
    return _Inputs({d: None if v is None else v.at(now) for d, v in published.items()}, days, console.legal_values, now)


def _unavailable() -> Response:
    return error_page(503, "Legal pages are unavailable", "This page cannot be served right now; try again later.")


async def legal_index(request: Request) -> Response:
    inputs = await _inputs(request)
    if inputs is None:
        return _unavailable()
    body = markdown(render_text(_source(None, None, LEGAL_DIR), values=inputs.values, window_days=inputs.window_days))
    docs = [{"doc": d, "title": TITLES[d], "versions": listing(d, inputs.published[d])} for d in DOCS]
    return page("legal.html", title="Legal", body=body.html, docs=docs, shown=None, versions=None, doc=None)


async def _document(request: Request, doc: str, version: str | None) -> Response:
    if doc not in DOCS:
        return error_page(404, "Not found", "There is no such legal document.")
    inputs = await _inputs(request)
    if inputs is None:
        return _unavailable()
    seen = inputs.published[doc]
    shown = shown_version(doc, seen, LEGAL_DIR) if version is None else version
    if shown is None or shown not in versions_on_disk(doc, LEGAL_DIR):
        return error_page(404, "Not found", f"There is no version {version} of this document.")
    text = render_text(_source(doc, shown, LEGAL_DIR), values=inputs.values, window_days=inputs.window_days)
    others = [v for v in listing(doc, seen) if v.version != shown]
    return page("legal.html", title=TITLES[doc], body=markdown(text).html, docs=None, doc=doc,
                shown=Listed(shown, _status(shown, seen)), versions=others)  # fmt: skip


async def legal_doc(request: Request) -> Response:
    return await _document(request, request.path_params["doc"], None)


async def legal_version(request: Request) -> Response:
    return await _document(request, request.path_params["doc"], request.path_params["version"])


_TRANSPARENCY = """
SELECT to_char(date_trunc('quarter', effective_at AT TIME ZONE 'UTC'), 'YYYY-"Q"Q') AS quarter, basis::text, count(*)
  FROM suppressions WHERE NOT is_lift GROUP BY 1, 2 ORDER BY 1 DESC, 2
"""


def transparency_cells(rows: Sequence[tuple[str, str, int]]) -> list[dict[str, Any]]:
    """One row per quarter, one cell per basis; every count below ``SMALL_CELL`` (zero included) reads "fewer than
    10", so no small count, and no document, outlet or requester, can be read from the page."""
    quarters: dict[str, dict[str, int]] = {}
    for quarter, basis, count in rows:
        quarters.setdefault(quarter, {})[basis] = int(count)
    return [{"quarter": q, "cells": {b: str(n) if n >= SMALL_CELL else f"fewer than {SMALL_CELL}"
                                     for b, n in counts.items()}} for q, counts in quarters.items()]  # fmt: skip


async def transparency(request: Request) -> Response:
    console = getattr(request.app.state.es, "console", None)
    if console is None:
        return _unavailable()
    try:
        async with console.connection() as conn:
            rows = await (await conn.execute(_TRANSPARENCY)).fetchall()
    except psycopg.Error:
        return _unavailable()
    table = transparency_cells(rows)
    bases = sorted({b for q in table for b in q["cells"]})
    return page("transparency.html", title="Transparency", quarters=table, bases=bases, small=SMALL_CELL)


LEGAL_ROUTES: Final = (
    Route("/legal", legal_index, methods=["GET"]),
    Route("/legal/transparency", transparency, methods=["GET"]),
    Route("/legal/{doc}", legal_doc, methods=["GET"]),
    Route("/legal/{doc}/{version}", legal_version, methods=["GET"]),
)


if __name__ == "__main__":
    sys.exit(main())
