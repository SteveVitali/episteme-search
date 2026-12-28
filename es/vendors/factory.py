"""The real-client rule (spec §11.4.5; REQ-E1-06; I-4, I-5): one guard every real outbound client is built through.

    Real clients are built only when ``ES_MODE`` is not ``test`` **and** their secret file exists (``drill`` refuses
    them too, Part 09 §9.10).

``require_real_client`` is that rule. Every factory of a real client calls it before building anything: the CC-NEWS
reader (``es.sources.ccnews.client.client_from_settings``, no secret), Voyage (``es.vendors.voyage``; M1.5 builds the
client behind it), Claude (M3.3) and GitHub (M4b.1). The mode is read twice, from the ``Settings`` the caller passes and
from the process environment, and either one being ``test`` or ``drill`` refuses. The test session sets
``ES_MODE=test`` in its environment (``tests/conftest.py``), so a test cannot build a real client even through a
``Settings`` it constructs itself. The refusal is a ``PermanentJobError``, so a job that asks for a real client where
none may exist fails at once rather than retrying. The secret's value is never read here: only whether the file exists
(I-8).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from es.config.settings import Settings
from es.worker.queue import PermanentJobError

__all__ = ["CONFIGURATION_REFUSALS", "FAULT_REFUSALS", "REAL_CLIENT_MODES", "RealClientRefusedError",
           "require_real_client"]  # fmt: skip

REAL_CLIENT_MODES = frozenset({"production"})  # never "test" or "drill"

# Every ``code`` of ``RealClientRefusedError`` and its subclasses is in exactly one of these (a unit test walks them).
# A configuration refusal is a client disabled on purpose; the worker's ``jobs-failed`` count leaves its failed jobs
# out (Part 09 §9.11; ADR-087). A fault refusal still counts: ``real_client_refused`` is raised both for the mode and
# for a missing secret file, and in a production job either means the VM is misconfigured or a secret is missing. The
# configuration set grows only by an ADR line naming the new code and why it is configuration, not a fault.
CONFIGURATION_REFUSALS = frozenset({"ccnews_client_disabled"})  # ES_MODE test or drill, or no ES_CCNEWS_CONTACT_URL
FAULT_REFUSALS = frozenset({"real_client_refused"})


class RealClientRefusedError(PermanentJobError):
    """A real vendor or source client was asked for where the rule forbids one."""

    code: ClassVar[str | None] = "real_client_refused"


def require_real_client(
    settings: Settings, *, service: str, secret_file: Path | None, environ: Mapping[str, str] | None = None
) -> None:
    """Refuse unless both the settings' mode and the environment's ``ES_MODE`` (default ``production``) allow real
    clients and, for a client that has one, its secret file exists."""
    env_mode = (os.environ if environ is None else environ).get("ES_MODE", "").strip() or "production"
    for mode in (settings.mode, env_mode):
        if mode not in REAL_CLIENT_MODES:
            raise RealClientRefusedError(f"{service}: no real client in ES_MODE={mode} (spec §11.4.5)")
    if secret_file is not None and not secret_file.is_file():
        raise RealClientRefusedError(f"{service}: no real client without its secret file")
