"""P1 URL identity: ``url_canon/1`` (spec Part 04 §4.8; REQ-A3-01, REQ-C3-11, REQ-A1-04; ADR-008).

One pure function, ``canonicalize``, serves ingest and EP-03 (M2.1 calls it; nothing else canonicalizes a URL). It is a
rule-for-rule port of the canonicalizer at the commit HUMAN-H21 pins, and its ported conformance cases are this
module's tests (``tests/unit/test_canon.py``):

- scheme and host: ``http`` or ``https`` only, lower case, IDN to ASCII (IDNA 2003, unassigned code points allowed),
  one trailing host dot, the user info and the scheme's default port dropped;
- path: percent-encoding hex in upper case, unreserved characters decoded, dot segments removed, an empty path ``/``;
- the fragment dropped; the tracking parameters of ``TRACKING`` and every ``utm_*`` dropped, the others kept in order,
  unless the host has an ``id_params`` rule (``config/url_canon.toml``), which names the ones kept;
- a result the port's URI parser would refuse (a space, ``|``, a bad escape) is refused, never keyed.

``url_key`` is the canonical URL without its scheme and ``url_key_hash`` the first 16 bytes of its SHA-256
(``es.ids``). The version is ``url_canon/1``, or ``url_canon/1+idp.<8 hex>`` for a host with an ``id_params`` rule, so a
change of that host's rule changes the version its keys carry; it is stored as ``documents.url_canon_vid`` through
``register_url_canon_vid``.

The second pure function, ``UrlCanonicalizer.link``, says what a page's ``rel=canonical`` means: adopted on the same
registrable domain unless it is a site or section root, adopted across domains for an AMP page on an AMP cache,
otherwise a ``syndicates_from`` hint for the dedup ladder (§4.9), never a merge. ``og:url`` is not consulted. Only
ingest calls it (``identity``). Nothing is fetched, so no redirect arises (§4.8 "Redirects").
"""

from __future__ import annotations

import hashlib
import re
import string
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any
from urllib.parse import urljoin, urlsplit

import psycopg
import tldextract

from es import ids
from es.config.url_canon import load_id_params
from es.db.versions import ensure_version
from es.registry.hosts import psl_extractor

__all__ = [
    "AMP_CACHES",
    "TRACKING",
    "TRACKING_PREFIXES",
    "URL_CANON_COMPONENT",
    "VERSION",
    "Adopt",
    "CanonError",
    "CanonicalLink",
    "CanonicalUrl",
    "Identity",
    "Refused",
    "SyndicatesFrom",
    "UrlCanonicalizer",
    "canonicalize",
    "default_canonicalizer",
    "register_url_canon_vid",
]

VERSION = "url_canon/1"  # bumped whenever a rule, the deny-list or the key form changes
URL_CANON_COMPONENT = "url_canon"

# §4.8 "Query": dropped by name, and by prefix (``utm_*``).
TRACKING = frozenset(
    [
        "fbclid",
        "gclid",
        "dclid",
        "gbraid",
        "wbraid",
        "msclkid",
        "yclid",
        "igshid",
        "mc_cid",
        "mc_eid",
        "_ga",
        "_gl",
        "_hsenc",
        "_hsmi",
        "mkt_tok",
        "ref_src",
        "cmpid",
        "ocid",
        "ncid",
        "smid",
        "sr_share",
    ]
)
TRACKING_PREFIXES = ("utm_",)
AMP_CACHES = frozenset({"ampproject.org", "bing-amp.com"})

_DEFAULT_PORTS = {"http": "80", "https": "443"}
_SHAPE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://([^/?#]*)([^?#]*)(?:\?([^#]*))?(?:#.*)?")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
# The port keyed only what java.net.URI parses (RFC 2396 with RFC 2732's brackets): these ASCII characters, a
# well-formed escape, or a non-ASCII character that is neither a control nor a space ("other").
_PATH_ASCII = frozenset(string.ascii_letters + string.digits + "-_.!~*'()" + ":@&=+$," + ";/")
_QUERY_ASCII = _PATH_ASCII | frozenset("?[]")
_HOST_ASCII = frozenset(string.ascii_lowercase + string.digits + "-._~!$&'()*+,;=")
_TRIM = "".join(chr(c) for c in range(0x21))  # String.trim: every character up to U+0020


class CanonError(ValueError):
    """A URL ``url_canon/1`` refuses: not an absolute http(s) URL, no host, or not a URI once normalized."""


@dataclass(frozen=True, slots=True)
class CanonicalUrl:
    """One canonical article URL: the URL, its ``url_key`` (without the scheme) and that key's hash, the registrable
    domain of its host (None when the suffix list gives none) and the version it was keyed under."""

    url: str
    url_key: str
    registrable_domain: str | None
    version: str
    url_key_hash: bytes = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "url_key_hash", ids.url_key_hash(self.url_key))


@dataclass(frozen=True, slots=True)
class Adopt:
    """The page's ``rel=canonical`` is its identity."""

    canonical: CanonicalUrl


@dataclass(frozen=True, slots=True)
class SyndicatesFrom:
    """A cross-domain ``rel=canonical``: a hint for §4.9's exact decision, never a merge."""

    origin: CanonicalUrl


@dataclass(frozen=True, slots=True)
class Refused:
    """A ``rel=canonical`` that is ignored: not canonicalizable, a 4xx, or a site or section root."""

    reason: str


type CanonicalLink = Adopt | SyndicatesFrom | Refused


@dataclass(frozen=True, slots=True)
class Identity:
    """A capture's identity (REQ-A1-04): ``canonical`` (the adopted ``rel=canonical``, else the fetched URL,
    canonicalized), the ``fetched_url`` exactly as captured (never rewritten), what the page's link meant, and the
    ``syndicates_from`` hint it gave, if any."""

    canonical: CanonicalUrl
    fetched_url: str
    link: CanonicalLink | None
    syndicates_from: CanonicalUrl | None


def _trim(value: str) -> str:
    return value.strip(_TRIM)


def _percent(value: str) -> str:
    """RFC 3986 §6.2.2.1 and 2: escapes of unreserved characters decoded, every other escape's hex in upper case."""

    def one(match: re.Match[str]) -> str:
        char = chr(int(match.group(1), 16))
        return char if char in _UNRESERVED else "%" + match.group(1).upper()

    return _ESCAPE.sub(one, value)


def _dots(path: str) -> str:
    """RFC 3986 §5.2.4 on an absolute path, as the port folds it; an empty path is ``/``."""
    segments = path.split("/")[1:]
    out: list[str] = []
    for segment in segments:
        if segment == ".":
            continue
        if segment == "..":
            if out:
                out.pop()
            continue
        out.append(segment)
    trailing = "/" if out and segments and segments[-1] in {".", ".."} else ""
    return "/" + "/".join(out) + trailing


def _authority(authority: str, scheme: str) -> str:
    host_port = authority[authority.rfind("@") + 1 :]
    host, colon, port = host_port.partition(":")
    host = host.removesuffix(".")
    try:
        ascii_host = host.encode("idna").decode("ascii").lower() if host else ""
    except UnicodeError:
        ascii_host = ""
    if not ascii_host:
        raise CanonError(f"no host in {authority[:200]!r}")
    if any(c not in _HOST_ASCII for c in ascii_host):
        raise CanonError(f"not a host: {ascii_host[:200]!r}")
    if colon and port and not (port.isascii() and port.isdigit()):
        raise CanonError(f"not a port: {port[:20]!r}")
    keep_port = bool(port) and port != _DEFAULT_PORTS[scheme]
    return ascii_host + (":" + port if keep_port else "")


def _other(char: str) -> bool:
    """java.net.URI's "other": not US-ASCII, not a control (``isISOControl``), not a space (``isSpaceChar``)."""
    code = ord(char)
    return code > 0x7F and not 0x80 <= code <= 0x9F and unicodedata.category(char) not in {"Zs", "Zl", "Zp"}


def _uri_component(value: str, allowed: frozenset[str]) -> bool:
    i = 0
    while i < len(value):
        char = value[i]
        if char == "%":
            if not _ESCAPE.match(value, i):
                return False
            i += 3
            continue
        if char not in allowed and not _other(char):
            return False
        i += 1
    return True


def _param_name(param: str) -> str:
    return param.partition("=")[0].lower()


class UrlCanonicalizer:
    """``url_canon/1`` with its per-host ``id_params`` rules (host → the parameter names kept). ``extractor`` gives
    registrable domains: the bundled Public Suffix List snapshot (M0.4) unless a test passes the test registry's."""

    def __init__(
        self,
        id_params: Mapping[str, frozenset[str]] | None = None,
        extractor: tldextract.TLDExtract | None = None,
    ) -> None:
        self._id_params = {host: frozenset(names) for host, names in (id_params or {}).items()}
        self._extract = extractor or psl_extractor()

    def version_of(self, host: str) -> str:
        """The version a host's keys carry: ``url_canon/1``, or ``+idp.`` and 8 hex of its sorted ``id_params``."""
        names = self._id_params.get(host)
        if names is None:
            return VERSION
        digest = hashlib.sha256(",".join(sorted(names)).encode("utf-8")).hexdigest()
        return f"{VERSION}+idp.{digest[:8]}"

    def registrable_domain(self, host: str) -> str | None:
        return self._extract(host).top_domain_under_public_suffix or None

    def _kept(self, query: str | None, host: str) -> str | None:
        params = [_percent(p) for p in (query or "").split("&") if p]
        params = [
            p
            for p in params
            if _param_name(p) not in TRACKING and not any(_param_name(p).startswith(x) for x in TRACKING_PREFIXES)
        ]
        names = self._id_params.get(host)
        if names is not None:
            params = [p for p in params if _param_name(p) in names]
        return "&".join(params) if params else None

    def canonicalize(self, raw: str) -> CanonicalUrl:
        """``raw``'s canonical form; ``CanonError`` when ``url_canon/1`` refuses it."""
        match = _SHAPE.fullmatch(_trim(raw))
        if match is None:
            raise CanonError(f"not an absolute URL: {raw[:200]!r}")
        scheme = match.group(1).lower()
        if scheme not in _DEFAULT_PORTS:
            raise CanonError(f"not an http(s) URL: {raw[:200]!r}")
        host_port = _authority(match.group(2), scheme)
        host = host_port.partition(":")[0]
        path = _dots(_percent(match.group(3)))
        query = self._kept(match.group(4), host)
        if not _uri_component(path, _PATH_ASCII) or (query is not None and not _uri_component(query, _QUERY_ASCII)):
            raise CanonError(f"not a URI once normalized: {raw[:200]!r}")
        rest = path + ("?" + query if query is not None else "")
        return CanonicalUrl(
            url=f"{scheme}://{host_port}{rest}",
            url_key=host_port + rest,
            registrable_domain=self.registrable_domain(host),
            version=self.version_of(host),
        )

    def link(self, page: CanonicalUrl, href: str, *, amp: bool, status: int | None = None) -> CanonicalLink:
        """What ``page``'s declared ``rel=canonical`` ``href`` means (``amp``: the page is an AMP page; ``status``: the
        canonical's HTTP status when known, which ingest never knows, since nothing is fetched)."""
        try:
            target = self.canonicalize(urljoin(page.url, _trim(href)))
        except (CanonError, ValueError) as refused:
            return Refused(str(refused))
        if status is not None and 400 <= status < 500:
            return Refused("4xx")
        if self._root(target, page):
            return Refused("a section or home root")
        if _same_site(target, page) or (amp and page.registrable_domain in AMP_CACHES):
            return Adopt(target)
        return SyndicatesFrom(target)

    @staticmethod
    def _root(target: CanonicalUrl, page: CanonicalUrl) -> bool:
        """A home or section root: the site root, or a query-less path the page sits under. On the same registrable
        domain the paths are compared, so a section root on a sibling host (``www.``) is caught as well."""
        target_path = urlsplit(target.url).path
        if target_path == "/":
            return True
        if "?" in target.url:
            return False
        if _same_site(target, page):
            page_path = urlsplit(page.url).path
            return target_path != page_path and page_path.startswith(target_path.removesuffix("/") + "/")
        return target.url_key != page.url_key and page.url_key.startswith(target.url_key.removesuffix("/") + "/")

    def identity(self, fetched_url: str, canonical_href: str | None) -> Identity:
        """A capture's identity: the fetched URL canonicalized, then its ``rel=canonical`` applied. ``CanonError``
        when the fetched URL itself is refused. S4 reports no AMP flag; a page served from an AMP cache is an AMP page
        (a cache serves nothing else), and for any other page the flag cannot change the outcome (ADR-008)."""
        page = self.canonicalize(fetched_url)
        if canonical_href is None:
            return Identity(page, fetched_url, None, None)
        link = self.link(page, canonical_href, amp=page.registrable_domain in AMP_CACHES)
        match link:
            case Adopt(canonical):
                return Identity(canonical, fetched_url, link, None)
            case SyndicatesFrom(origin):
                return Identity(page, fetched_url, link, origin)
            case Refused():
                return Identity(page, fetched_url, link, None)


@cache
def default_canonicalizer() -> UrlCanonicalizer:
    """The product's canonicalizer: the bundled suffix list and ``config/url_canon.toml``'s ``id_params`` rules."""
    return UrlCanonicalizer(load_id_params())


def _same_site(a: CanonicalUrl, b: CanonicalUrl) -> bool:
    """One registrable domain; a host with none (an address, an unlisted suffix) is the same site only as itself."""
    if a.registrable_domain is None or b.registrable_domain is None:
        return a.url_key.partition("/")[0] == b.url_key.partition("/")[0]
    return a.registrable_domain == b.registrable_domain


def canonicalize(raw: str) -> CanonicalUrl:
    """The one identity function of §4.8 (ingest and EP-03): ``raw``'s canonical URL under the configured rules."""
    return default_canonicalizer().canonicalize(raw)


async def register_url_canon_vid(conn: psycopg.AsyncConnection[Any], version: str) -> int:
    """``documents.url_canon_vid`` for ``version`` (``CanonicalUrl.version``), registered in ``pipeline_versions``."""
    if version != VERSION and not re.fullmatch(re.escape(VERSION) + r"\+idp\.[0-9a-f]{8}", version):
        raise ValueError(f"not a url_canon/1 version: {version!r}")
    return await ensure_version(conn, URL_CANON_COMPONENT, version)
