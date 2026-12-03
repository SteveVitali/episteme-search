"""The one loader of ``config/url_canon.toml``: url_canon/1's per-host ``id_params`` rules (spec Part 04 §4.8).

The file holds one table, ``[id_params]``, mapping a host (lower case, as ``canonicalize`` writes it, without a port)
to the parameter names that host keeps (lower case, as the canonicalizer compares them). Anything else is refused, so a
typo fails loudly rather than silently keying a host's articles together.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

__all__ = ["URL_CANON_FILE", "UrlCanonConfigError", "load_id_params"]

URL_CANON_FILE = Path(__file__).resolve().parents[2] / "config" / "url_canon.toml"
_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")


class UrlCanonConfigError(ValueError):
    """The file holds something other than well-formed ``id_params`` rules."""


def load_id_params(path: Path = URL_CANON_FILE) -> dict[str, frozenset[str]]:
    """Host → the parameter names it keeps."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    if set(data) - {"id_params"}:
        raise UrlCanonConfigError(f"{path.name}: only [id_params] is allowed, found {sorted(set(data))}")
    rules: dict[str, frozenset[str]] = {}
    for host, names in data.get("id_params", {}).items():
        if not _HOST.match(host) or ".." in host:
            raise UrlCanonConfigError(f"{path.name}: {host!r} is not a lower-case host")
        if not isinstance(names, list) or not names:
            raise UrlCanonConfigError(f"{path.name}: {host} needs a non-empty list of parameter names")
        if any(not isinstance(n, str) or not n or n != n.lower() or "=" in n or "&" in n for n in names):
            raise UrlCanonConfigError(f"{path.name}: {host}'s parameter names must be non-empty lower-case strings")
        if len(set(names)) != len(names):
            raise UrlCanonConfigError(f"{path.name}: {host} names a parameter twice")
        rules[host] = frozenset(names)
    return rules
