"""The console base (spec Part 08 §8.9: "The API application renders every page with Jinja2 and one CSS file"; §8.2:
"The console ships no JavaScript"; M4b.1 owns the base, ADR-067).

- ``ENVIRONMENT``: one Jinja2 environment over ``es/console/templates``, autoescaping every template (``.html``), with
  ``StrictUndefined`` so a page missing a value fails its test instead of rendering a blank.
- ``base.html``: the layout every page extends (title, the one stylesheet, a header naming the service, the status
  line of §8.8 (``es.console.status``), a footer).
- ``CSS_PATH``: the one CSS file, ``es/console/static/console.css``, served by ``css``.
- ``page``: a rendered page as an ``HTMLResponse``; ``error_page``: the one HTML error page (status, title, message),
  which every console failure uses; ``refusal_page``: a refusal that says when to try again.

The page headers of §8.2 (``Content-Security-Policy`` and the rest) are M4b.2's, applied to every HTML page there; the
middleware already sends ``Cache-Control: no-store`` on every response outside ``/v1`` that sets none.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

from es.config.brand import BRAND
from es.console.status import current as status_line

__all__ = [
    "CSS_FILE",
    "CSS_PATH",
    "ENVIRONMENT",
    "TEMPLATES",
    "css",
    "error_page",
    "page",
    "refusal_page",
    "render",
]

TEMPLATES: Final = Path(__file__).resolve().parent / "templates"
CSS_FILE: Final = Path(__file__).resolve().parent / "static" / "console.css"
CSS_PATH: Final = "/static/console.css"

ENVIRONMENT: Final = Environment(
    loader=FileSystemLoader(TEMPLATES),
    autoescape=select_autoescape(enabled_extensions=("html",), default_for_string=True, default=True),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)
ENVIRONMENT.globals.update(service_name=BRAND.api_title, css_path=CSS_PATH, status_line=status_line)


def render(template: str, **context: Any) -> str:
    return ENVIRONMENT.get_template(template).render(**context)


def page(template: str, *, status: int = 200, headers: Mapping[str, str] | None = None, **context: Any) -> HTMLResponse:
    return HTMLResponse(render(template, **context), status_code=status, headers=dict(headers or {}))


def error_page(status: int, title: str, message: str, *, headers: Mapping[str, str] | None = None) -> HTMLResponse:
    """The one HTML error page: a console path answers HTML, errors included (§8.9)."""
    return page("error.html", status=status, headers=headers, title=title, message=message)


def refusal_page(
    status: int, title: str, message: str, *, when: str, headers: Mapping[str, str] | None = None
) -> HTMLResponse:
    """A sign-in or sign-up refusal: a plain page that says when to try again (§8.1)."""
    return page("refused.html", status=status, headers=headers, title=title, message=message, when=when)


_CSS: Final = CSS_FILE.read_bytes()


async def css(request: Request) -> Response:
    """The one CSS file. It holds no user data, so shared caches may keep it for an hour."""
    return Response(_CSS, media_type="text/css; charset=utf-8", headers={"Cache-Control": "public, max-age=3600"})
