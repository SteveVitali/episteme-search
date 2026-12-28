"""``es-probe``: the operator's nine checks through the public name (Part 09 §9.9 "The probe"; REQ-D1-16; ADR-077).

The operator runs ``sudo es-probe`` on ``es-vm`` from the launch checklist: on the staging CA, on the production CA,
after RB-6, RB-10 and RB-11, and after an RB-1 release that changes the Caddyfile or the proxy digest. It gates no
deploy and never runs by itself. Each check prints one JSON line (``{"check": n, "name": …, "pass": …, "detail": …}``);
the exit is 0 only when every check run passed.

| # | Check | Pass |
|---|---|---|
| 1 | DNS | A is the static address only; no AAAA; CAA exactly §9.3's two records |
| 2 | TLS | Let's Encrypt's chain: the staging CA's (a ``(STAGING)`` issuer name) while ``ES_ACME_DIR`` names it, is
        empty or unset, else the production CA's, verified against the system's trust store; SAN exactly the host,
        10 days left or more, TLS 1.2 or later, HSTS present |
| 3 | Port 80 | connection refused, zero bytes |
| 4 | Wrong SNI; wrong Host | handshake failure; 421 |
| 5 | ``/healthz`` | 200, the applied release's digest, the gate open |
| 6 | Probe stream | 100 s, no gap over 15 s, not cut (its ``done`` event arrives) |
| 7 | Spoofed forwarding headers on ``/healthz`` | ``client_ip`` global and not the spoofed value |
| 8 | Over HTTP/1.1: a 24 KiB header; a 17 KiB body | 431; the app's 413 problem |
| 9 | MCP ``tools/list`` with an agent User-Agent, and with none, under ``probe_api_key`` | 200 (with the key absent:
        the app's 401 ``unauthenticated`` problem for both) |

Every connection goes to the static address on 443 with the public name as SNI and ``Host``, as a client on the
Internet would reach it. ``Net`` is that I/O (``SystemNet`` on the VM, a fake in the unit tests); the checks are the
pass rules over what it reads. Off the VM (the ``tls internal`` Compose test) checks 1 to 3 cannot run and the caller
is no global address, which ``Probe(local=True)`` allows in check 7.
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

__all__ = ["CHECKS", "CertInfo", "Probe", "Reply", "StreamReading", "SystemNet", "acme_directory", "acme_staging",
           "issuer_ca", "main", "read_env_file"]  # fmt: skip

CHECKS = {1: "dns", 2: "tls", 3: "port-80", 4: "sni-and-host", 5: "healthz", 6: "probe-stream", 7: "forwarding",
          8: "limits", 9: "mcp"}  # fmt: skip
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
LETS_ENCRYPT = "Let's Encrypt"  # the organisation of every issuing CA, staging and production (ADR-085)
MARKER = "(staging)"  # in some name of every staging CA, matched case-insensitively (ADR-085)
CA_NAMES = {"staging": "the staging CA's", "production": "the production CA's", None: "another CA's"}
CAA = {'0 issue "letsencrypt.org"', '0 issuewild ";"'}  # §9.3
MIN_LEFT = timedelta(days=10)
STREAM_PATH = "/internal/probe/stream"  # es.ops.probe_stream.PROBE_PATH (a unit test holds them equal)
STREAM_S = 100
MAX_GAP_S = 15
SPOOFED = "203.0.113.7"
SPOOF_HEADERS = {"X-Forwarded-For": SPOOFED, "Forwarded": f"for={SPOOFED}", "X-Real-IP": SPOOFED,
                 "True-Client-IP": SPOOFED}  # fmt: skip
HEADER_BYTES = 24 * 1024  # §9.9: 24 KiB, not 16_F1's 17 KiB, because of Caddy's slack (§9.5)
BODY_BYTES = 17 * 1024  # above the app's 16 KiB (Part 01 §1.3), below the proxy's 64 KiB
AGENT = "Claude-User/1.0 (+es-probe)"
MCP_PATH = "/v1/mcp"
MCP_VERSION = "2026-07-28"  # the revision §7.9 serves: sessionless, the version in _meta
PROBLEM = "application/problem+json"
SECRETS = Path("/run/es/secrets/host")  # es-secrets' host files (es_host.secrets: probe_key, probe_api_key)
CURRENT_ENV = Path("/opt/es/current/release.env")
HOST_ENV = Path("/etc/es/host.env")


@dataclass(frozen=True)
class Reply:
    status: int
    headers: dict[str, str]  # lower-case names
    body: bytes = b""

    def json(self) -> Any:
        return json.loads(self.body or b"null")


@dataclass(frozen=True)
class CertInfo:
    issuer: tuple[tuple[str, str], ...]  # the issuer's attributes as openssl prints them, in order: (name, value)
    san: tuple[str, ...]
    not_after: datetime

    @property
    def organization(self) -> str:  # the first organizationName, empty when absent
        return next((value for name, value in self.issuer if name == "organizationName"), "")

    @property
    def common_name(self) -> str:  # the first commonName, empty when absent
        return next((value for name, value in self.issuer if name == "commonName"), "")


@dataclass(frozen=True)
class StreamReading:
    status: int
    seconds: float  # from the request to the stream's end
    max_gap: float  # the longest silence between two reads
    done: bool  # the `done` event arrived (the stream ran its course rather than being cut)


class Net(Protocol):
    def dig(self, name: str, rtype: str) -> list[str]: ...
    def tls(self, sni: str, *, verify: bool) -> tuple[str, bytes]: ...  # (TLS version, leaf DER); ssl.SSLError
    def x509(self, der: bytes) -> CertInfo: ...
    def plain(self, port: int) -> str: ...  # "refused", "timeout" or "open:<n bytes>"
    def request(self, method: str, path: str, headers: dict[str, str], body: bytes = b"") -> Reply: ...
    def stream(self, path: str, headers: dict[str, str], limit_s: float) -> StreamReading: ...
    def now(self) -> datetime: ...


@dataclass
class Probe:
    net: Net
    host: str
    address: str  # the static address
    release: str  # the applied app digest (/opt/es/current/release.env)
    probe_key: bytes
    probe_api_key: bytes | None = None
    staging: bool = True  # ES_ACME_DIR names the staging CA
    local: bool = False  # off the VM: the caller has no global address (check 7)
    results: list[dict[str, Any]] = field(default_factory=list)
    passed: dict[int, str] = field(default_factory=dict, init=False, repr=False)  # a check's own passing detail

    def run(self, checks: Sequence[int] = tuple(CHECKS), emit: Callable[[str], None] = print) -> bool:
        ok = True
        for number in checks:
            try:
                failure = getattr(self, f"check_{number}")()
            except (OSError, ssl.SSLError, http.client.HTTPException, ValueError, subprocess.SubprocessError) as exc:
                failure = f"{type(exc).__name__}: {exc}"[:300]
            detail = failure or self.passed.get(number, "ok")
            result = {"check": number, "name": CHECKS[number], "pass": failure is None, "detail": detail}
            self.results.append(result)
            emit(json.dumps(result, sort_keys=True))
            ok = ok and failure is None
        return ok

    def _get(self, path: str, extra: dict[str, str] | None = None, host: str | None = None) -> Reply:
        return self.net.request("GET", path, {"Host": host or self.host, **(extra or {})})

    def check_1(self) -> str | None:
        a, aaaa, caa = (sorted(self.net.dig(self.host, rtype)) for rtype in ("A", "AAAA", "CAA"))
        if a != [self.address]:
            return f"A is {a}, not the static address {self.address} only"
        if aaaa:
            return f"an AAAA record exists ({aaaa})"
        if set(caa) != CAA or len(caa) != len(CAA):
            return f"CAA is {caa}, not {sorted(CAA)}"
        return None

    def check_2(self) -> str | None:
        version, der = self.net.tls(self.host, verify=not self.staging)  # production: the system's trust store
        if version not in ("TLSv1.2", "TLSv1.3"):
            return f"TLS version {version}"
        cert = self.net.x509(der)
        expected, found = ("staging" if self.staging else "production"), issuer_ca(cert)
        issuer = f"issuer O={json.dumps(cert.organization)}, CN={json.dumps(cert.common_name)}"
        if found != expected:
            return f"{issuer} is {CA_NAMES[found]}, not the {expected} CA's"
        if cert.san != (self.host,):
            return f"SAN {list(cert.san)}, not exactly {self.host}"
        left = cert.not_after - self.net.now()
        if left < MIN_LEFT:
            return f"{left.days} days left, under {MIN_LEFT.days}"
        if "strict-transport-security" not in self._get("/healthz").headers:
            return "no Strict-Transport-Security header"
        self.passed[2] = f"ok: {issuer} ({found})"
        return None

    def check_3(self) -> str | None:
        outcome = self.net.plain(80)
        return None if outcome == "refused" else f"port 80: {outcome}, not refused"

    def check_4(self) -> str | None:
        try:
            self.net.tls("wrong-name.invalid", verify=False)
        except ssl.SSLError:
            pass
        else:
            return "a handshake with a wrong SNI succeeded"
        reply = self._get("/healthz", host="other-name.invalid")
        return None if reply.status == 421 else f"a wrong Host got {reply.status}, not 421"

    def check_5(self) -> str | None:
        reply = self._get("/healthz")
        body = reply.json() if reply.status == 200 else {}
        if reply.status != 200 or body.get("status") != "ok":
            return f"/healthz {reply.status}"
        if body.get("release") != self.release:
            return f"/healthz reports {body.get('release')}, not the applied {self.release}"
        return None

    def check_6(self) -> str | None:
        auth = {"Host": self.host, "Authorization": f"Bearer {self.probe_key.decode('ascii')}"}
        reading = self.net.stream(STREAM_PATH, auth, STREAM_S + 30)
        if reading.status != 200:
            return f"the stream answered {reading.status}"
        if reading.max_gap > MAX_GAP_S:
            return f"a gap of {reading.max_gap:.1f} s, over {MAX_GAP_S}"
        if not reading.done or reading.seconds < STREAM_S:
            return f"cut after {reading.seconds:.1f} s"
        return None

    def check_7(self) -> str | None:
        reply = self._get("/healthz", SPOOF_HEADERS)
        if reply.status != 200:
            return f"/healthz {reply.status}"
        seen = reply.json().get("client_ip")
        if seen == SPOOFED:
            return "client_ip is the spoofed value"
        if seen is None:
            return None if self.local else "client_ip is not a global address"
        if not ipaddress.ip_address(seen).is_global and not self.local:
            return f"client_ip {seen} is not global"
        return None

    def check_8(self) -> str | None:
        big = self._get("/healthz", {"X-Probe-Padding": "a" * HEADER_BYTES})
        if big.status != 431:
            return f"a 24 KiB header got {big.status}, not 431"
        body = b'{"padding":"' + b"a" * BODY_BYTES + b'"}'
        reply = self.net.request("POST", "/v1/monitors", {"Host": self.host, "Content-Type": "application/json"}, body)
        problem = reply.json() if reply.headers.get("content-type", "").startswith(PROBLEM) else {}
        if reply.status != 413 or not str(problem.get("type", "")).endswith("/payload-too-large"):
            return f"a 17 KiB body got {reply.status} {reply.headers.get('content-type')}, not the app's 413 problem"
        return None

    def check_9(self) -> str | None:
        meta = {
            "io.modelcontextprotocol/protocolVersion": MCP_VERSION,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": meta}}).encode()
        headers = {
            "Host": self.host,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_VERSION,
            "Mcp-Method": "tools/list",
        }
        if self.probe_api_key:
            headers["Authorization"] = f"Bearer {self.probe_api_key.decode('ascii')}"
        for agent in (AGENT, None):
            sent = {**headers, **({"User-Agent": agent} if agent else {})}
            reply = self.net.request("POST", MCP_PATH, sent, body)
            who = "an agent User-Agent" if agent else "no User-Agent"
            if self.probe_api_key:
                if reply.status != 200:
                    return f"tools/list with {who} got {reply.status}, not 200"
            else:  # the member is absent: the app's own 401 problem (§9.9)
                problem = reply.json() if reply.headers.get("content-type", "").startswith(PROBLEM) else {}
                if reply.status != 401 or not str(problem.get("type", "")).endswith("/unauthenticated"):
                    return f"without probe_api_key, tools/list with {who} got {reply.status}, not the 401 problem"
        return None


class SystemNet:
    """Sockets to ``address``:``port`` with the public name as SNI; ``dig`` and ``openssl`` (install.sh's packages)."""

    def __init__(
        self,
        host: str,
        address: str,
        *,
        port: int = 443,
        trust: ssl.SSLContext | None = None,
        verify: bool = True,
        timeout: float = 30,
    ) -> None:
        self.host, self.address, self.port, self.timeout = host, address, port, timeout
        if trust is None:
            trust = ssl.create_default_context()
            if not verify:  # the staging CA is in no trust store; check 2 reads its chain by name
                trust.check_hostname = False
                trust.verify_mode = ssl.CERT_NONE
        self.trust = trust

    def dig(self, name: str, rtype: str) -> list[str]:  # pragma: no cover - the VM's resolver
        done = subprocess.run(["/usr/bin/dig", "+short", name, rtype], capture_output=True, text=True,  # noqa: S603
                              check=True, timeout=30)  # fmt: skip
        return [line.strip() for line in done.stdout.splitlines() if line.strip()]

    def _wrap(self, sni: str, context: ssl.SSLContext, alpn: str = "http/1.1") -> ssl.SSLSocket:
        context.set_alpn_protocols([alpn])
        raw = socket.create_connection((self.address, self.port), timeout=self.timeout)
        try:
            return context.wrap_socket(raw, server_hostname=sni)
        except BaseException:
            raw.close()
            raise

    def tls(self, sni: str, *, verify: bool) -> tuple[str, bytes]:
        context = ssl.create_default_context()
        if not verify:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        with self._wrap(sni, context) as sock:
            return str(sock.version()), sock.getpeercert(binary_form=True) or b""

    def x509(self, der: bytes) -> CertInfo:  # pragma: no cover - openssl on the VM
        done = subprocess.run(["/usr/bin/openssl", "x509", "-inform", "DER", "-noout", "-issuer", "-enddate", "-ext",
                               "subjectAltName", "-nameopt", "multiline"], input=der, capture_output=True, check=True,
                              timeout=30)  # fmt: skip
        return parse_x509(done.stdout.decode("utf-8", "replace"))

    def plain(self, port: int) -> str:
        try:
            sock = socket.create_connection((self.address, port), timeout=10)
        except ConnectionRefusedError:
            return "refused"
        except TimeoutError:
            return "timeout"
        with sock:
            sock.settimeout(5)
            try:
                data = sock.recv(4096)
            except TimeoutError:
                data = b""
            return f"open:{len(data)} bytes"

    def _connection(self, sock: ssl.SSLSocket) -> http.client.HTTPConnection:
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        connection.sock = sock
        return connection

    def request(self, method: str, path: str, headers: dict[str, str], body: bytes = b"") -> Reply:
        connection = self._connection(self._wrap(self.host, self.trust))
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers.items():
                connection.putheader(name, value)
            if body or method == "POST":
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body or None)
            response = connection.getresponse()
            data = response.read()
            return Reply(response.status, {k.lower(): v for k, v in response.getheaders()}, data)
        finally:
            connection.close()

    def stream(self, path: str, headers: dict[str, str], limit_s: float) -> StreamReading:
        connection = self._connection(self._wrap(self.host, self.trust))
        start = last = time.monotonic()
        gap, tail, status = 0.0, b"", 0  # 0 until a status line arrives (a refused or reset connection)
        try:
            connection.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers.items():
                connection.putheader(name, value)
            connection.endheaders()
            response = connection.getresponse()
            status = response.status
            if status != 200:
                return StreamReading(status, time.monotonic() - start, 0.0, False)
            while time.monotonic() - start < limit_s:
                chunk = response.read1(4096)
                now = time.monotonic()
                if not chunk:
                    break
                gap, last = max(gap, now - last), now
                tail = (tail + chunk)[-256:]
            return StreamReading(200, last - start, gap, b"event: done" in tail)
        except (OSError, http.client.HTTPException):
            return StreamReading(status, last - start, max(gap, time.monotonic() - last), False)
        finally:
            connection.close()

    def now(self) -> datetime:
        from es.clock import SYSTEM_CLOCK  # noqa: PLC0415 -- the host tools' one clock (I-12); the release's es/

        return SYSTEM_CLOCK.now()


def parse_x509(text: str) -> CertInfo:
    """``openssl x509 -noout -issuer -enddate -ext subjectAltName -nameopt multiline``'s output.

    Each unindented line is a header; the issuer is the indented ``name = value`` lines under ``issuer=``, up to the
    next header or the end. A multi-valued RDN is one line joined by `` + ``, kept whole under its first name.
    """
    issuer: list[tuple[str, str]] = []
    not_after, header, has_issuer = None, "", False
    san: tuple[str, ...] = ()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not line[:1].isspace():
            header = stripped
            has_issuer = has_issuer or header.startswith("issuer=")
            if header.startswith("notAfter="):
                stamp = header.removeprefix("notAfter=")
                not_after = datetime.strptime(stamp, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)
            elif header.startswith("X509v3 Subject Alternative Name") and i + 1 < len(lines):
                san = tuple(part.strip().removeprefix("DNS:") for part in lines[i + 1].split(","))
        elif header == "issuer=" and "=" in stripped:
            name, _, value = stripped.partition("=")
            issuer.append((name.strip(), value.strip()))
    if not has_issuer:
        raise ValueError("openssl printed no issuer")
    if not issuer:  # an empty block, or the one-line form (no -nameopt multiline)
        raise ValueError("openssl printed an issuer with no attribute")
    if not_after is None:
        raise ValueError("openssl printed no notAfter")
    return CertInfo(tuple(issuer), san, not_after)


def issuer_ca(cert: CertInfo) -> str | None:
    """Which Let's Encrypt CA issued ``cert``, by its issuer's names: ``"staging"``, ``"production"`` or None.

    Staging: ``(STAGING)`` in any attribute, and the organisation, less a leading marker and its space, is Let's
    Encrypt (``O=Let's Encrypt, CN=(STAGING) …`` now; ``O=(STAGING) Let's Encrypt`` in the older hierarchy).
    Production: the organisation is Let's Encrypt and no attribute carries the marker. Anything else is None.
    """
    organization = cert.organization
    if not any(MARKER in value.lower() for _, value in cert.issuer):
        return "production" if organization == LETS_ENCRYPT else None
    if organization[: len(MARKER)].lower() == MARKER:
        organization = organization[len(MARKER) :].removeprefix(" ")
    return "staging" if organization == LETS_ENCRYPT else None


def _env_value(path: Path, name: str) -> str | None:  # es-deploy's own release.env: one line per key, no quotes
    with contextlib.suppress(FileNotFoundError):
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip('"')
    return None


_ENV_LINE = re.compile(r"(?:export\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*[=:]\s*(.*)")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"'}


def _env_line_value(raw: str) -> str:
    """One value as Compose reads it: a quoted one up to its closing quote (``\\`` escapes the quote; in double quotes
    also ``\\n``, ``\\r``, ``\\t`` and ``\\\\``), an unquoted one up to an inline comment (`` #``), spaces stripped."""
    quote = raw[:1]
    if quote not in ("'", '"'):
        return raw.split(" #", 1)[0].strip()
    out, i = [], 1
    while i < len(raw) and raw[i] != quote:
        char = raw[i]
        if char == "\\" and i + 1 < len(raw) and (raw[i + 1] == quote or quote == '"'):
            i += 1
            char = _ESCAPES.get(raw[i], "\\" + raw[i]) if quote == '"' else quote
        out.append(char)
        i += 1
    return "".join(out)


def read_env_file(path: Path) -> dict[str, str]:
    """``path``'s variables as ``docker compose --env-file`` reads them (Docker's ".env file syntax"; ADR-085): ``#``
    lines and blank lines skipped, ``=`` or ``:`` between key and value, an optional ``export``, single quotes literal,
    double quotes with escapes, an unquoted value ending at `` #`` (a space, not a tab), a leading byte-order mark
    skipped, and the last line of a key winning. Not followed, as ``/etc/es/host.env`` holds none of them: interpolation
    (``$``), multi-line values, and the refusal of an unterminated quote. A missing file is empty."""
    found: dict[str, str] = {}
    with contextlib.suppress(FileNotFoundError):
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            match = _ENV_LINE.fullmatch(line.strip())
            if match:
                found[match.group(1)] = _env_line_value(match.group(2))
    return found


def acme_directory(path: Path = HOST_ENV) -> str:
    """The ACME directory the proxy uses: ``ES_ACME_DIR`` from ``path``, the staging directory when it is unset or
    empty, as ``compose.prod.yaml``'s ``${ES_ACME_DIR:-<staging>}`` reads it (the ops check's certificate read too)."""
    return read_env_file(path).get("ES_ACME_DIR") or STAGING


def acme_staging(path: Path = HOST_ENV) -> bool:
    """Check 2's expectation: the staging CA while ``ES_ACME_DIR`` is unset, empty or the staging directory."""
    return acme_directory(path) == STAGING


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - the VM's entry
    """``es-probe [--checks 1,2,…]``: every check by default; exit 0 when all passed, 1 otherwise, 2 for usage."""
    import argparse  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    from es.config.brand import BRAND  # noqa: PLC0415  # /opt/es/host/lib/config/brand.toml (install.sh)

    parser = argparse.ArgumentParser(prog="es-probe", description="The nine checks of Part 09 §9.9.")
    parser.add_argument("--checks", default=",".join(str(n) for n in CHECKS), help="e.g. 4,5,6 (default: all)")
    args = parser.parse_args(argv)
    try:
        checks = [int(n) for n in args.checks.split(",")]
    except ValueError:
        parser.error("--checks takes numbers 1 to 9")
    if not set(checks) <= set(CHECKS):
        parser.error("--checks takes numbers 1 to 9")
    meta = (
        "http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip"
    )
    request = urllib.request.Request(meta, headers={"Metadata-Flavor": "Google"})
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the metadata server only
        address = response.read().decode().strip()
    staging = acme_staging(HOST_ENV)
    api_key = SECRETS / "es-app-keys.probe_api_key"
    probe = Probe(
        SystemNet(BRAND.public_host, address, verify=not staging), BRAND.public_host, address,
        _env_value(CURRENT_ENV, "ES_APP_DIGEST") or "", (SECRETS / "es-app-keys.probe_key").read_bytes().strip(),
        api_key.read_bytes().strip() or None if api_key.is_file() else None, staging=staging,
    )  # fmt: skip
    return 0 if probe.run(checks) else 1
