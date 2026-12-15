"""The vendor-client pattern (manifest ruling (a); spec Part 09 §9.7, §9.8, Part 11 §11.4.5; I-4, I-8, I-16).

Every real vendor client (Voyage here; Claude in ``es.llm.client``, GitHub at M4b.1) is built the same way, on M0.5's
host-pinned primitive (``es.vendors.pinned``), which stays the one place a client is bound to its hosts:

1. ``require_real_client`` (M0.8's rule): no real client in ``ES_MODE=test`` or ``drill``, nor without its secret file;
2. the key is read through M1.2a's secret-file reader (``SecretFiles.require``), never from the environment;
3. the HTTP client is ``pinned_client`` over the vendor's ``HostPin``, so any other host is refused before a byte is
   sent, redirects included.

``VendorSpec`` names the three; ``vendor_key`` applies the first two and ``build_vendor_http`` all three, in order.
``send`` maps a vendor's answer onto its error classes (``VendorErrors``): a timeout, 429, 5xx, 400 and any other
non-2xx. An error carries no response text and no request text (I-1): the worker records only its class and code. A
timeout records whether the request may have reached the vendor (``sent``): a connect or pool timeout did not, any
later one may have, and Part 05 §5.11.2 records a possibly billed call as ``orphaned``."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from es.config.secrets import SecretFiles
from es.config.settings import Settings
from es.vendors.factory import require_real_client
from es.vendors.pinned import HostPin, pinned_client

__all__ = ["VendorErrors", "VendorSpec", "VendorTimeoutError", "build_vendor_http", "send", "vendor_key"]


class VendorTimeoutError(Exception):
    """The base every vendor's timeout error derives from: ``sent`` says whether the request may have been billed."""

    def __init__(self, *, sent: bool = True) -> None:
        super().__init__()
        self.sent = sent


@dataclass(frozen=True, slots=True)
class VendorErrors:
    """A vendor's error classes, by what its API answered."""

    timeout: type[VendorTimeoutError]
    rate_limited: type[Exception]
    server: type[Exception]
    bad_request: type[Exception]
    other: type[Exception]


@dataclass(frozen=True, slots=True)
class VendorSpec:
    service: str  # the name ``require_real_client`` and the logs use
    pin: HostPin
    secret: str  # its file in ``es.config.secrets.SECRET_FILES``


def vendor_key(spec: VendorSpec, settings: Settings) -> bytes:
    """The key of ``spec``, or a refusal (``RealClientRefusedError``, ``SecretMissingError``). The rule runs before the
    secret is read, so a test or drill process never opens the file."""
    files = SecretFiles.from_settings(settings)
    require_real_client(settings, service=spec.service, secret_file=files.path(spec.secret))
    return files.require(spec.secret)


def build_vendor_http(spec: VendorSpec, settings: Settings, *, timeout: float) -> tuple[httpx.Client, bytes]:
    """The real HTTP client of ``spec`` and its key, or ``vendor_key``'s refusal."""
    key = vendor_key(spec, settings)
    return pinned_client(spec.pin, timeout=httpx.Timeout(timeout), follow_redirects=False), key


_NOT_SENT = (httpx.ConnectTimeout, httpx.PoolTimeout)


def send(
    client: httpx.Client,
    errors: VendorErrors,
    path: str,
    *,
    json: Mapping[str, Any],
    headers: Mapping[str, str],
    timeout: float | None = None,
) -> dict[str, Any]:
    """POST ``json`` to ``path`` on the pinned client; the JSON object answered, or the vendor's error class."""
    per_call: Any = httpx.USE_CLIENT_DEFAULT if timeout is None else timeout
    try:
        response = client.post(path, json=dict(json), headers=dict(headers), timeout=per_call)
    except httpx.TimeoutException as exc:
        raise errors.timeout(sent=not isinstance(exc, _NOT_SENT)) from None
    except httpx.TransportError:
        raise errors.server() from None  # the connection failed: retried like a 5xx (§4.12)
    status = response.status_code
    if status == 429:
        raise errors.rate_limited()
    if status >= 500:
        raise errors.server()
    if status == 400:
        raise errors.bad_request()
    if not 200 <= status < 300:
        raise errors.other()
    try:
        body = response.json()
    except ValueError:
        raise errors.server() from None
    if not isinstance(body, dict):
        raise errors.server()
    return body
