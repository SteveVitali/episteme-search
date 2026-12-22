"""The docs build and the public pages it feeds (spec Part 08 §8.9 "Docs build", §8.8's changelog; REQ-C6-26,
REQ-A1-09, REQ-B2-43; M4b.3, ADR-069).

**Build** (``python -m es.console.site build``, ``make docs``, a step of ``test``; the image runs it in its ``site``
stage): every ``docs/site/*.md`` is a Jinja template over the build's context (the quotas from
``config/quotas.toml``, the problem registry, the brand, the current API version), then Markdown
(``es.console.markdown``). ``home.md`` is ``/``, ``index.md`` is ``/docs`` and ``<name>.md`` is ``/docs/<name>``.
``/docs/reference`` is generated from the OpenAPI document (EP-17's, built from the one registry: I-10).
``/changelog`` and ``/changelog.atom`` come from ``CHANGELOG.md``. The build fails (``DocsBuildError``) on a link to
an internal path or anchor that does not exist, a relative link, and an OpenAPI operation or schema absent from the
reference. The result is one file, ``build/site/site.json``: each path's title and HTML body. Nothing is fetched from
elsewhere and nothing renders in the client.

**Serve** (``SITE_ROUTES``): each page is the built body inside ``base.html``, rendered per request so the status line
is current; the feed is served as built. Without a built site the routes answer the 503 page.

**CHANGELOG.md**: entries are ``## YYYY-MM-DD — Title`` headings, newest first, each followed by its Markdown body; a
date is the day the change took effect, written by hand (Atom's ``updated`` is that day's midnight UTC).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final
from xml.sax.saxutils import escape, quoteattr

from jinja2 import Environment, StrictUndefined
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from es.api.problems import PROBLEMS
from es.api.versioning import VERSIONS, current_version
from es.config.brand import BRAND, Brand
from es.config.quotas import Quotas, load_quotas
from es.console.markdown import Rendered, render, slug
from es.console.pages import error_page, page
from es.console.pages import render as render_template

__all__ = [
    "CHANGELOG",
    "SITE_FILE",
    "SITE_ROUTES",
    "SOURCES",
    "DocsBuildError",
    "Page",
    "Site",
    "build_site",
    "changelog_entries",
    "main",
]

ROOT: Final = Path(__file__).resolve().parents[2]
SOURCES: Final = ROOT / "docs" / "site"
CHANGELOG: Final = ROOT / "CHANGELOG.md"
SITE_FILE: Final = ROOT / "build" / "site" / "site.json"
REFERENCE: Final = "/docs/reference"
ATOM: Final = "/changelog.atom"
_ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2}) — (.+)$")
_EXTERNAL = ("https://", "http://", "mailto:")
# Paths the application serves outside the build that a page may link to: the console's (es.console.routes), the
# coverage page, the public API documents (EP-16, EP-17) and the legal documents (M4b.4; `/legal/{doc}` is a template).
_SERVED_ELSEWHERE: Final = ("/coverage", "/signin", "/account", "/v1/openapi.json", "/v1/versions", "/legal/terms",
                            "/legal/acceptable-use", "/legal/privacy")  # fmt: skip


class DocsBuildError(ValueError):
    """The docs build refused: a broken internal link, an operation missing from the reference, a bad source."""


@dataclass(frozen=True)
class Page:
    title: str
    html: str


@dataclass(frozen=True)
class Site:
    pages: Mapping[str, Page]
    atom: str

    def to_json(self) -> str:
        pages = {path: {"title": p.title, "html": p.html} for path, p in self.pages.items()}
        return json.dumps({"pages": pages, "atom": self.atom}, ensure_ascii=False, sort_keys=True, indent=1)

    @classmethod
    def from_json(cls, text: str) -> Site:
        raw = json.loads(text)
        return cls({path: Page(p["title"], p["html"]) for path, p in raw["pages"].items()}, raw["atom"])

    @classmethod
    def load(cls, path: Path = SITE_FILE) -> Site | None:
        """The built site, or ``None`` when it was not built (the routes then answer 503)."""
        return cls.from_json(path.read_text(encoding="utf-8")) if path.is_file() else None


# ---- the build ------------------------------------------------------------------------------------------------------


def _context(quotas: Quotas, brand: Brand) -> dict[str, Any]:
    plan = quotas.plan()
    return {
        "plan": dict(plan.items()),
        "service": dict(quotas.service.items()),
        "problems": sorted(PROBLEMS.values(), key=lambda p: (p.status, p.slug)),
        "brand": brand,
        "api_version": current_version(VERSIONS).version,
    }


# Markdown out, escaped by the renderer; comments are `{## … ##}`, so a heading's `{#anchor}` stays Markdown.
_SOURCE_ENV: Final = Environment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True,  # noqa: S701
                                 comment_start_string="{##", comment_end_string="##}")  # fmt: skip


def _path_of(source: Path) -> str:
    return {"home": "/", "index": "/docs"}.get(source.stem, f"/docs/{source.stem}")


def _schema_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def _type_of(schema: Mapping[str, Any]) -> str:
    if "$ref" in schema:
        return _schema_name(schema["$ref"])
    if "anyOf" in schema or "oneOf" in schema:
        return " or ".join(_type_of(s) for s in schema.get("anyOf", schema.get("oneOf", [])))
    if schema.get("type") == "array":
        return f"array of {_type_of(schema.get('items', {}))}"
    if "const" in schema:
        return json.dumps(schema["const"])
    if "enum" in schema:
        return " | ".join(json.dumps(v) for v in schema["enum"])
    return str(schema.get("type", "any"))


_ID: Final = re.compile(r'\bid="([^"]+)"')


def _operations(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = []
    for path, methods in sorted(document["paths"].items()):
        for method, op in sorted(methods.items()):
            params = []
            for given in op.get("parameters", []):
                param = document["components"]["parameters"][_schema_name(given["$ref"])] if "$ref" in given else given
                params.append({"name": param["name"], "in": param["in"], "required": param.get("required", False),
                               "type": _type_of(param.get("schema", {}))})  # fmt: skip
            body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            responses = []
            for status, response in sorted(op["responses"].items()):
                content = response.get("content", {})
                media = {m: _type_of(c.get("schema", {})) for m, c in content.items()}
                responses.append({"status": status, "media": media, "problem": "$ref" in response})
            out.append({
                "id": f"op-{op['operationId']}", "method": method.upper(), "path": path, "summary": op.get("summary"),
                "scope": op.get("x-episteme-scope"), "quota": op.get("x-episteme-quota"),
                "class": op.get("x-episteme-endpoint-class"), "params": params,
                "body": None if body is None else _type_of(body), "responses": responses,
            })  # fmt: skip
    return out


def _schemas(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = []
    for name, schema in sorted(document["components"]["schemas"].items()):
        required = set(schema.get("required", []))
        fields = [{"name": field, "type": _type_of(spec), "required": field in required,
                   "verbatim": spec.get("x-episteme-verbatim"), "clock": spec.get("x-episteme-clock")}
                  for field, spec in schema.get("properties", {}).items()]  # fmt: skip
        out.append({"id": f"schema-{name}", "name": name, "fields": fields,
                    "type": None if fields else _type_of(schema)})  # fmt: skip
    return out


def reference(document: Mapping[str, Any]) -> Rendered:
    """``/docs/reference``: every operation and every schema of the document, each under its own anchor. The anchors
    are read back from the rendered HTML, so a template that drops one fails the build's check."""
    operations, schemas = _operations(document), _schemas(document)
    body = render_template("_reference.html", operations=operations, schemas=schemas,
                           title=document["info"]["title"], version=document["info"]["version"])  # fmt: skip
    links = [f"#schema-{name}" for name in re.findall(r'href="#schema-([^"]+)"', body)]
    return Rendered(body, "API reference", links, set(_ID.findall(body)))


def changelog_entries(text: str) -> list[tuple[date, str, str]]:
    """``CHANGELOG.md``'s entries, newest first: (date, title, Markdown body). Refuses an entry out of order."""
    entries: list[tuple[date, str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            match = _ENTRY.match(line)
            if match is None:
                raise DocsBuildError(f"CHANGELOG.md: {line!r} is not '## YYYY-MM-DD — Title'")
            entries.append((date.fromisoformat(match.group(1)), match.group(2).strip(), []))
        elif entries:
            entries[-1][2].append(line)
    if not entries:
        raise DocsBuildError("CHANGELOG.md has no entry")
    days = [e[0] for e in entries]
    if days != sorted(days, reverse=True):
        raise DocsBuildError("CHANGELOG.md: entries are not newest first")
    keys = [(day, slug(title)) for day, title, _ in entries]
    if len(set(keys)) != len(keys):
        raise DocsBuildError(
            "CHANGELOG.md: two entries share a date and title (their anchors and feed ids would clash)"
        )
    return [(day, title, "\n".join(body).strip()) for day, title, body in entries]


def _entry_id(brand: Brand, day: date, title: str) -> str:
    host = brand.public_base_url.split("://", 1)[1]
    return f"tag:{host},{day.isoformat()}:changelog/{slug(title)}"


def atom_feed(entries: Sequence[tuple[date, str, str]], brand: Brand) -> str:
    """RFC 4287: the feed's id, title, updated, author and self link; each entry's id, title, updated, link and its
    HTML content (escaped)."""
    base = brand.public_base_url
    lines = ['<?xml version="1.0" encoding="utf-8"?>', '<feed xmlns="http://www.w3.org/2005/Atom">',
             f"<id>{escape(base)}/changelog</id>", f"<title>{escape(brand.api_title)} changelog</title>",
             f"<updated>{entries[0][0].isoformat()}T00:00:00Z</updated>",
             f"<author><name>{escape(brand.api_title)}</name></author>",
             f'<link rel="self" type="application/atom+xml" href={quoteattr(base + ATOM)}/>',
             f'<link rel="alternate" type="text/html" href={quoteattr(base + "/changelog")}/>']  # fmt: skip
    for day, title, body in entries:
        anchor = f"{base}/changelog#{day.isoformat()}-{slug(title)}"
        lines += ["<entry>", f"<id>{escape(_entry_id(brand, day, title))}</id>", f"<title>{escape(title)}</title>",
                  f"<updated>{day.isoformat()}T00:00:00Z</updated>",
                  f'<link rel="alternate" type="text/html" href={quoteattr(anchor)}/>',
                  f'<content type="html">{escape(render(body).html)}</content>', "</entry>"]  # fmt: skip
    lines.append("</feed>")
    return "\n".join(lines) + "\n"


def _changelog(entries: Sequence[tuple[date, str, str]]) -> Rendered:
    out = Rendered("", "Changelog")
    parts = [
        '<h1 id="changelog">Changelog</h1>',
        f'<p>Changes to the terms, quotas, API versions and incidents. <a href="{ATOM}">Atom feed</a>.</p>',
    ]
    for day, title, body in entries:
        anchor = f"{day.isoformat()}-{slug(title)}"
        rendered = render(body)
        out.links += rendered.links
        out.anchors.add(anchor)
        parts.append(f'<h2 id="{anchor}">{day.isoformat()} — {escape(title)}</h2>\n{rendered.html}')
    out.html = "\n".join(parts)
    return out


def _check_links(built: Mapping[str, Rendered], served: Sequence[str]) -> list[str]:
    problems = []
    for path, rendered in sorted(built.items()):
        for link in rendered.links:
            if link.startswith(_EXTERNAL):
                continue
            target, _, anchor = link.partition("#")
            target = target or path
            if target in built:
                if anchor and anchor not in built[target].anchors:
                    problems.append(f"{path}: link {link!r} names an anchor {target} does not have")
            elif target not in served or anchor:
                problems.append(f"{path}: broken internal link {link!r}")
    return problems


def build_site(
    *, sources: Path = SOURCES, changelog: Path = CHANGELOG, document: Mapping[str, Any] | None = None,
    quotas: Quotas | None = None, brand: Brand = BRAND, served: Sequence[str] | None = None,
) -> Site:  # fmt: skip
    if document is None:
        from es.api.app import create_app  # noqa: PLC0415 -- the application imports this module

        document = create_app().openapi()
    if served is None:
        from es.console.routes import CONSOLE_PATHS  # noqa: PLC0415 -- the routes import this module

        served = sorted(set(CONSOLE_PATHS) | set(_SERVED_ELSEWHERE))
    context = _context(quotas or load_quotas(), brand)
    built: dict[str, Rendered] = {}
    for source in sorted(sources.glob("*.md")):
        try:
            text = _SOURCE_ENV.from_string(source.read_text(encoding="utf-8")).render(**context)
            built[_path_of(source)] = render(text)
        except Exception as exc:
            raise DocsBuildError(f"{source.name}: {exc}") from exc
    built[REFERENCE] = reference(document)
    entries = changelog_entries(changelog.read_text(encoding="utf-8"))
    try:
        built["/changelog"] = _changelog(entries)
    except ValueError as exc:
        raise DocsBuildError(f"CHANGELOG.md: {exc}") from exc
    problems = _check_links(built, served)
    anchors = built[REFERENCE].anchors
    problems += [f"{REFERENCE}: operation {o['id']} missing" for o in _operations(document) if o["id"] not in anchors]
    problems += [f"{REFERENCE}: schema {s['id']} missing" for s in _schemas(document) if s["id"] not in anchors]
    problems += [f"{path}: no title (start it with a heading)" for path, r in built.items() if not r.title]
    if problems:
        raise DocsBuildError("; ".join(problems))
    pages = {path: Page(str(r.title), r.html) for path, r in sorted(built.items())}
    return Site(pages, atom_feed(entries, brand))


# ---- serving --------------------------------------------------------------------------------------------------------


def _site(request: Request) -> Site | None:
    return getattr(request.app.state.es, "site", None)


async def site_page(request: Request) -> Response:
    site = _site(request)
    if site is None:
        return error_page(503, "The documentation is unavailable", "The docs were not built; try again later.")
    path = request.url.path.rstrip("/") or "/"
    found = site.pages.get(path)
    if found is None:
        return error_page(404, "Not found", "There is no page at this address.")
    return page("site.html", title=found.title, body=found.html, headers={"Cache-Control": "public, max-age=300"})


async def atom(request: Request) -> Response:
    site = _site(request)
    if site is None:
        return error_page(503, "The changelog is unavailable", "The docs were not built; try again later.")
    return Response(site.atom, media_type="application/atom+xml; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=300"})  # fmt: skip


SITE_ROUTES: Final = (
    Route("/", site_page, methods=["GET"]),
    Route("/docs", site_page, methods=["GET"]),
    Route("/docs/{page}", site_page, methods=["GET"]),
    Route("/changelog", site_page, methods=["GET"]),
    Route(ATOM, atom, methods=["GET"]),
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m es.console.site")
    parser.add_argument("command", choices=("build",))
    parser.add_argument("--out", type=Path, default=SITE_FILE, help="the site file to write")
    args = parser.parse_args(argv)
    try:
        site = build_site()
    except DocsBuildError as exc:
        print(f"docs build failed: {exc}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(site.to_json(), encoding="utf-8")
    print(f"docs build: {len(site.pages)} pages, the Atom feed, written to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
