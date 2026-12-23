"""The HTTP API: app, the endpoint registry, envelope, problems, versioning, OpenAPI, routes (Part 01).

``es.api:app`` is the application the ``api`` service runs (``uvicorn es.api:app``); it is built on first access, so
importing a submodule builds nothing.
"""

from __future__ import annotations

from typing import Any

__all__ = ["API_LOG_FORMAT", "app"]

API_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s request_id=%(request_id)s %(message)s"


def __getattr__(name: str) -> Any:
    if name != "app":
        raise AttributeError(name)
    from es.api.app import production_app  # noqa: PLC0415 -- built on first access, not on import
    from es.obs.ops_alert import install_alert_bridge  # noqa: PLC0415
    from es.shell.redaction import configure_logging  # noqa: PLC0415
    from es.shell.request_log import install_request_handler  # noqa: PLC0415

    # The api process's logging: warnings from every library, INFO from this service's own loggers (a library's INFO
    # can name request URLs), through the redaction filter (Part 08 §8.4). Every record carries `request_id`; one
    # built elsewhere without it prints "-". The request line goes out alone, as JSON (Part 09 §9.11).
    configure_logging(API_LOG_FORMAT)
    install_request_handler()
    install_alert_bridge("api")  # every ALERT line also writes the ops.alert line A2 matches (Part 09 §9.11)
    application = production_app()
    globals()["app"] = application
    return application
