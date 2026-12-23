"""``es-capper``'s entry for Cloud Run functions (Part 09 §9.2; REQ-D1-03): the Functions Framework calls
``es_capper`` with the Pub/Sub CloudEvent of each budget notification on ``es-budget-topic``.

The function's environment names its target (``ES_CAPPER_*``, set by ``ops/infra``); the token is ``es-capper@``'s,
from the metadata server; the wall clock is read only through ``es.clock`` (I-12). A raised error makes the trigger
retry the event (``es_capper.core``).
"""

from __future__ import annotations

import os

import functions_framework
from cloudevents.http.event import CloudEvent
from es_capper.core import Target, handle
from es_capper.gcp import GcpRest

from es.clock import SYSTEM_CLOCK

__all__ = ["es_capper"]


@functions_framework.cloud_event
def es_capper(event: CloudEvent) -> None:
    target = Target.from_env(os.environ)
    handle(event.get_data() or {}, GcpRest.from_metadata(), SYSTEM_CLOCK, target)
