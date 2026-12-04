"""The HTTP API: app, the endpoint registry, envelope, problems, versioning, OpenAPI, routes (Part 01).

``es.api:app`` is the application the ``api`` service runs (``uvicorn es.api:app``); it is built on first access, so
importing a submodule builds nothing.
"""

from __future__ import annotations

import logging
from typing import Any

__all__ = ["app"]


def __getattr__(name: str) -> Any:
    if name != "app":
        raise AttributeError(name)
    from es.api.app import production_app  # noqa: PLC0415 -- built on first access, not on import

    # The api process's logging: warnings from every library, INFO from this service's own loggers (a library's INFO
    # can name request URLs). Every record carries `request_id`; one built elsewhere without it prints "-".
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s request_id=%(request_id)s %(message)s", defaults={"request_id": "-"}
        )
    )
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    logging.getLogger("es").setLevel(logging.INFO)
    application = production_app()
    globals()["app"] = application
    return application
