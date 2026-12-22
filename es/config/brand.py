"""The one loader of ``config/brand.toml``: the deployment's public names.

The public base URL (§1.2.1), the registrable domain of §7.6's host rule, the API title and description, and the
problem-type base (Appendix D.2); derived from them, EP-16's ``versions_url`` and WH-1's ``webhook_user_agent``. The
host and the problem-type base are reserved strings of the spec's Appendix D.2, so a change to them is a spec
amendment, not a configuration tweak; the title and description are recorded by the
dated OpenAPI snapshot under ``docs/api/``. The loader refuses a missing or unknown key, a URL that is not
``https://``, and a problem base without its trailing slash, rather than fall back to a default. Later public names
(the MCP allowed hosts, the OAuth callback, the CORS origin, the webhook ``User-Agent``) are added here as keys,
never as literals elsewhere (manifest "Public safety").
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

__all__ = ["BRAND", "BRAND_FILE", "Brand", "BrandConfigError", "load_brand", "parse_brand"]

BRAND_FILE = Path(__file__).resolve().parents[2] / "config" / "brand.toml"


class BrandConfigError(ValueError):
    """A missing, unknown or malformed public name."""


def _https(key: str, value: str) -> None:
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
        raise BrandConfigError(f"brand.{key} is an https:// URL without query or fragment, not {value!r}")


@dataclass(frozen=True, slots=True)
class Brand:
    """The values of ``config/brand.toml``. ``versions_url`` is derived: the base URL + ``/v1/versions`` (EP-16)."""

    public_base_url: str
    registrable_domain: str
    api_title: str
    api_description: str
    problem_type_base: str

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            if not isinstance(value, str) or not value.strip():
                raise BrandConfigError(f"brand.{f.name} is a non-empty string")
        _https("public_base_url", self.public_base_url)
        if self.public_base_url.endswith("/") or urlsplit(self.public_base_url).path:
            raise BrandConfigError("brand.public_base_url is an origin without a path or trailing slash")
        _https("problem_type_base", self.problem_type_base)
        if not self.problem_type_base.endswith("/"):
            raise BrandConfigError("brand.problem_type_base ends with '/' (a problem's type is the base + its slug)")
        domain = self.registrable_domain
        if "/" in domain or ":" in domain or "." not in domain or domain != domain.lower():
            raise BrandConfigError(f"brand.registrable_domain is a lower-case domain name, not {domain!r}")

    @property
    def versions_url(self) -> str:
        return self.public_base_url + "/v1/versions"

    @property
    def public_host(self) -> str:
        """The base URL's host (with its port, if it names one): MCP's one allowed ``Host`` (Part 07 §7.9, M4a.5)."""
        return urlsplit(self.public_base_url).netloc

    @property
    def public_origin(self) -> str:
        """The base URL as an origin: MCP's one allowed ``Origin`` (Part 07 §7.9, Part 01 §1.14; M4a.5). The base URL is
        an origin already (no path, no trailing slash), so this is it, named for what it is used as."""
        return self.public_base_url

    @property
    def oauth_callback_url(self) -> str:
        """The GitHub OAuth app's callback (Part 08 §8.1, the ``episteme-search`` app's row; M4b.1), derived from the
        base URL: the ``redirect_uri`` of the authorize URL and of the code exchange."""
        return self.public_base_url + "/auth/github/callback"

    @property
    def webhook_user_agent(self) -> str:
        """WH-1's ``User-Agent`` (Part 01 §1.12.5): the product token and the receiver documentation's URL, derived
        from the base URL (M4a.4)."""
        return f"episteme-search-webhooks/1 (+{self.public_base_url}/docs/webhooks)"


def parse_brand(data: dict[str, Any]) -> Brand:
    names = [f.name for f in fields(Brand)]
    missing = [n for n in names if n not in data]
    if missing:
        raise BrandConfigError(f"brand.{missing[0]} is missing")
    unknown = sorted(set(data) - set(names))
    if unknown:
        raise BrandConfigError(f"brand.{unknown[0]} is not a known key")
    return Brand(**{n: data[n] for n in names})


def load_brand(path: Path = BRAND_FILE) -> Brand:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise BrandConfigError(f"{path.name}: {exc}") from None
    return parse_brand(data)


BRAND = load_brand()  # the committed file, read once at import
