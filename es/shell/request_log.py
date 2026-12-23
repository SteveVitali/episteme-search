"""The request line (Part 09 §9.11 "Request log"; REQ-D1-24, REQ-B1-45; I-1, I-8, I-9).

The api writes exactly one line per request, a JSON object on the logger ``es.request``. Docker's journald driver
takes it, and the Ops Agent parses it (``parse_json``) into the ``_Default`` bucket, kept 30 days:

``request_id``, ``account_id``, ``key_id``, ``endpoint_id``, ``surface``, ``api_version`` (ids only); ``status``,
``latency_ms``, ``units``; ``client_ip`` (the one helper's, §9.6); ``q``, the query text, on search (EP-01's ``q``)
and Ask (EP-06's ``question``) only, once step 8 has parsed it. With Part 02 §2.12's other stores, this line is the only
place query text is kept. ``route`` is the matched route's template, never the client's path or query (ADR-011).

- Never logged: body text, keys, tokens, prompt text, SQL parameters. Every value is an id, a number or the template;
  ``q`` is the parsed value, redacted here (§8.4's ``redact``) before the line is serialized, so the line stays one
  JSON object (the handlers' filter, which redacts a whole message, would cut it at a ``cookie:`` in a query).
- While the GCP control file is in force (``es.ops.control_file``: the current month at 1.0 or more), a 2xx line is
  kept with probability 0.1 and carries ``sample_rate``; 5xx, every other status and a request with no response are
  always kept. The file is read at most once a minute.
- ``install_request_handler`` is the api process's: the line goes out alone, as JSON, on standard output (journald
  priority 6, not stderr's 3), and the text handlers of ``configure_logging`` do not repeat it. Without it (tests)
  the record propagates like any other.
- ``units`` is what the request's usage events recorded (``es.shell.metering``), in a ``Units`` holder the
  middleware puts on the context and an MCP call's twin context shares (``es.mcp.facade.CARRIED``).
"""

from __future__ import annotations

import json
import logging
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from es.clock import SYSTEM_CLOCK, Clock
from es.ops.control_file import CONTROL_FILE, ControlFileError, read_control
from es.shell.admission import AdmissionContext
from es.shell.auth import outcome as auth_outcome
from es.shell.redaction import install_redaction, redact

__all__ = [
    "CONTROL_REREAD_S", "QUERY_FIELDS", "REQUEST_LOGGER", "SAMPLE_RATE", "UNITS_KEY", "RequestLog", "Units",
    "install_request_handler", "units_of",
]  # fmt: skip

log = logging.getLogger("es.request")
REQUEST_LOGGER = log.name
_warn = logging.getLogger("es.shell.request_log")  # not on es.request, whose stream is the JSON lines alone
SAMPLE_RATE = 0.1  # §9.11: 2xx lines at 10% while the control file reads >= 1.0
CONTROL_REREAD_S = 60.0
# EP-01 search (``query.q``), EP-06 Ask (``body.question``): the only lines that carry query text. An MCP call's
# arguments are inside its JSON-RPC body, which step 8 does not parse: its line carries none.
QUERY_FIELDS = {1: ("query", "q"), 6: ("body", "question")}
UNITS_KEY = "es.request.units"  # ctx.extras: the units the usage event recorded (es.shell.metering)
MCP_ENDPOINT = 18


@dataclass
class Units:
    """The units the request's usage events recorded (a holder, so an MCP twin context adds to the request's)."""

    value: int = 0


def units_of(ctx: AdmissionContext) -> Units:
    found = ctx.extras.get(UNITS_KEY)
    if not isinstance(found, Units):
        found = ctx.extras[UNITS_KEY] = Units()
    return found


class RequestLog:
    """Builds and writes the line. ``control`` is the control file's path; ``rng`` decides the 10% sample."""

    def __init__(self, clock: Clock = SYSTEM_CLOCK, control: Path = CONTROL_FILE, rng: random.Random | None = None):
        self._clock = clock
        self._control = control
        self._rng = rng or random.Random()  # noqa: S311 -- a log sample, not a secret
        self._over: bool = False
        self._read_at: float | None = None

    def over_budget(self) -> bool:
        if self._read_at is None or time.monotonic() - self._read_at >= CONTROL_REREAD_S:
            self._read_at = time.monotonic()
            try:
                reading = read_control(self._control)
            except (ControlFileError, OSError) as exc:  # keep every line rather than lose one to a bad file
                _warn.warning("request-line sampling off: the control file is unreadable (%s)", type(exc).__name__)
                reading = None
            self._over = reading is not None and reading.over_budget(self._clock.now())
        return self._over

    def fields(self, ctx: AdmissionContext, status: int | None, latency_ms: float, route: str) -> dict[str, Any]:
        entry = ctx.entry
        key = auth_outcome(ctx).key
        address = ctx.extras.get("client_ip")
        line: dict[str, Any] = {
            "request_id": ctx.request_id,
            "account_id": str(key.account_id) if key is not None else None,
            "key_id": str(key.key_id) if key is not None else None,
            "endpoint_id": entry.endpoint_id if entry is not None else None,
            "surface": ("mcp" if entry.endpoint_id == MCP_ENDPOINT else "rest") if entry is not None else None,
            "api_version": ctx.api_version.version if ctx.api_version is not None else None,
            "status": status,
            "latency_ms": round(latency_ms),
            "units": units_of(ctx).value,
            "client_ip": str(address.address) if address is not None else None,
            "route": route,
        }
        where = QUERY_FIELDS.get(entry.endpoint_id) if entry is not None else None
        if where is not None:
            text = getattr(getattr(ctx.parsed, where[0], None), where[1], None)
            if isinstance(text, str):
                line["q"] = redact(text)
        return line

    def write(self, ctx: AdmissionContext, status: int | None, started: float, route: str) -> None:
        line = self.fields(ctx, status, (time.monotonic() - started) * 1000, route)
        if status is not None and 200 <= status < 300 and self.over_budget():
            if self._rng.random() >= SAMPLE_RATE:
                return
            line["sample_rate"] = SAMPLE_RATE
        # Redacted field by field above: the handlers' whole-message filter is told so (it would cut the JSON).
        log.info("%s", json.dumps(line, separators=(",", ":")), extra={"es_redacted": True})


class _NotRequestLines(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.name != REQUEST_LOGGER


def install_request_handler(stream: IO[str] | None = None) -> logging.Handler:
    """The api process's: ``es.request`` writes its JSON alone on a handler of its own (``%(message)s``, standard
    output), and the root logger's handlers leave those records out."""
    handler = install_redaction(logging.StreamHandler(stream or sys.stdout))
    handler.setFormatter(logging.Formatter("%(message)s"))
    for existing in logging.getLogger().handlers:
        if not any(isinstance(f, _NotRequestLines) for f in existing.filters):
            existing.addFilter(_NotRequestLines())
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return handler
