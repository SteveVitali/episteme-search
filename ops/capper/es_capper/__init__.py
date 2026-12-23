"""``es-capper``, the GCP backstop of Part 09 §9.2 (REQ-D1-03): a Cloud Run function (Python 3.14) on
``es-budget-topic`` that runs as ``es-capper@``, outside the VM it may stop, so a compromised VM cannot silence it.

``core`` holds the rule with its clients and clock injected; ``gcp`` the three calls it may make (instance get and
stop, the control object's upload), on the standard library; ``../main.py`` the Functions Framework entry. The
deployed source is this directory with ``es/__init__.py`` and ``es/clock.py`` beside it and a requirements file
built from ``uv.lock`` (``ops/infra/es_infra/capper.py``; ADR-072).
"""
