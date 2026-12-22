"""``python -m es.api``: the ``api`` service's start command (spec Part 03 §3.1; Part 09 §9.6; 16_F1 D5).

uvicorn serves ``es.api:app`` with two workers on uvloop, without its access log (the line would hold the query
string, I-9; the application logs the route template only, ADR-011), with the redaction filter on uvicorn's own log
handlers (Part 08 §8.4), and with ``--proxy-headers`` trusting
``X-Forwarded-For`` and ``X-Forwarded-Proto`` only from ``config/edge.toml``'s ``forwarded_allow_ips``: the proxy's
fixed address, so the TCP peer Caddy saw becomes the client and any other peer is itself the client (F5). The
addresses are read from the one file rather than repeated in the Compose files, so the trust setting has one source.

The settings, the required secret files, the Claude configuration (``es.llm.startup``: a priced model, no fallback) and
the window (REQ-F2-17: ``search_window()`` not NULL, read as ``es_api``) are checked here, before uvicorn forks, and a
changed price table (``audit_log``) and a changed output gate (its ``guard`` version) are recorded once: uvicorn's
supervisor restarts a worker whose import fails, so a missing secret or key found only in the workers would loop
instead of refusing the start."""

from __future__ import annotations

import copy
import sys
from typing import Any

import psycopg
import uvicorn
from uvicorn.config import LOGGING_CONFIG

from es.config.edge import EdgeConfigError, load_edge
from es.config.llm import LlmConfigError
from es.config.prices import Prices, PricesError
from es.config.quotas import QuotasError
from es.config.secrets import SecretFiles, SecretMissingError, database_conninfo
from es.config.settings import Settings, SettingsError
from es.console.legal import LegalTextError
from es.db.window import WindowUnsetError, require_window_sync
from es.llm.limits import load_limits
from es.llm.startup import checked_config, record_prices, register_guard

__all__ = [
    "GRACE_S",
    "HOST",
    "KEEP_ALIVE_S",
    "PORT",
    "WORKERS",
    "main",
    "record_prices_at_start",
    "register_guard_at_start",
    "require_window_at_start",
    "uvicorn_log_config",
    "uvicorn_options",
]

HOST = "0.0.0.0"  # noqa: S104 -- inside the container; the `edge` network and the proxy bound what reaches it
PORT = 8000
WORKERS = 2
KEEP_ALIVE_S = 75  # §9.5: longer than the proxy keeps an idle connection, so it is never the one to find it closed
# §9.5: what a stopping worker gives its open responses. It then cancels them, and a stream settles and frees its leases
# (``es.api.sse``) in the 2 s that Compose's ``stop_grace_period`` leaves before the kill.
GRACE_S = 10


def uvicorn_log_config() -> dict[str, Any]:
    """uvicorn's own logging configuration with the redaction filter on each of its handlers (Part 08 §8.4): its error
    log writes the traceback of an exception that leaves the application, and an exception's text can hold a URL."""
    config = copy.deepcopy(LOGGING_CONFIG)
    config["filters"] = {"redact": {"()": "es.shell.redaction.RedactionFilter"}}
    for handler in config["handlers"].values():
        handler["filters"] = ["redact"]
    return config


def uvicorn_options() -> dict[str, object]:
    edge = load_edge()
    return {
        "host": HOST,
        "port": PORT,
        "workers": WORKERS,
        "loop": "uvloop",
        "access_log": False,
        "log_config": uvicorn_log_config(),
        "proxy_headers": True,
        "forwarded_allow_ips": list(edge.client_ip.forwarded_allow_ips),
        "timeout_keep_alive": KEEP_ALIVE_S,
        "timeout_graceful_shutdown": GRACE_S,
    }


def _start_connection(settings: Settings, files: SecretFiles) -> psycopg.Connection[Any]:
    return psycopg.connect(database_conninfo(settings, files), connect_timeout=10, application_name="es-api-start")


def require_window_at_start(settings: Settings, files: SecretFiles) -> None:
    """REQ-F2-17: the start is refused while ``search_window()`` is NULL (``es.db.window``), read here once as
    ``es_api`` before uvicorn forks, so a missing key fails the start instead of restarting workers forever."""
    with _start_connection(settings, files) as conn:
        require_window_sync(conn)


def record_prices_at_start(settings: Settings, files: SecretFiles, prices: Prices) -> None:
    """REQ-C4-18: a price table that differs from the last one recorded writes its ``audit_log`` row."""
    with _start_connection(settings, files) as conn:
        record_prices(conn, prices)


def register_guard_at_start(settings: Settings, files: SecretFiles) -> None:
    """Part 06 §6.5 "Versioning": the output gate's version row, for the rules this release ships."""
    with _start_connection(settings, files) as conn:
        register_guard(conn)


def main() -> int:
    from es.api.app import start_inputs  # noqa: PLC0415 -- the application's modules load only when starting

    try:
        options = uvicorn_options()
        load_limits()  # refuses a plan whose limits its leases cannot hold
        settings, files = start_inputs()
        _, prices = checked_config()
        require_window_at_start(settings, files)
        record_prices_at_start(settings, files, prices)
        register_guard_at_start(settings, files)
    except (
        EdgeConfigError, LegalTextError, LlmConfigError, OSError, PricesError, QuotasError, SettingsError,
        SecretMissingError, WindowUnsetError, psycopg.Error,
    ) as exc:  # fmt: skip
        print(f"api: {exc}", file=sys.stderr)
        return 2
    uvicorn.run("es.api:app", **options)  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":
    sys.exit(main())
