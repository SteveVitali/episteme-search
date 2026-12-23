"""Test only (``tests/images/test_deploy_compose.py``): a ``/__test/sleep?s=N`` route on the api, so the ``es-deploy``
Compose test can hold requests of known length open across a restart (Part 09 §9.9 "What a deploy costs the caller").

The test mounts this directory into its ``api`` container and puts it first on ``PYTHONPATH`` with
``ES_TEST_SLEEP_ROUTE=1``; Python imports ``sitecustomize`` in every process, so each uvicorn worker builds its
application with the route. Never in an image and never on the VM.
"""

from __future__ import annotations

import os

if os.environ.get("ES_TEST_SLEEP_ROUTE") == "1":
    import asyncio
    from typing import Any

    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    import es.api.app as _app

    _production_app = _app.production_app

    async def _sleep(request: Request) -> JSONResponse:
        seconds = float(request.query_params.get("s", "0"))
        await asyncio.sleep(seconds)
        return JSONResponse({"slept": seconds})

    def _with_sleep(*args: Any, **kwargs: Any) -> Any:
        application = _production_app(*args, **kwargs)
        application.router.routes.insert(0, Route("/__test/sleep", _sleep, methods=["GET", "POST"]))
        return application

    _app.production_app = _with_sleep
    # Importing the submodule bound it as the package's `app`; drop that, so `es.api:app` is built by the package's
    # own lazy `__getattr__`, as in production.
    import es.api as _package

    vars(_package).pop("app", None)
