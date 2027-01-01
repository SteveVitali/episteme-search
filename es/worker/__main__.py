"""``python -m es.worker``: the one worker process (spec Part 03 §3.8; the command both Compose files name).

It reads ``ES_DATABASE_URL`` (``es.config.Settings``), refuses an Episteme source enabled without its prerequisites
(``es.config.sources``, §11.12) and refuses to start without its secret files (the webhook master and ``cursor_key``,
Part 09 §9.8; M4a.4), runs the resident loops with the production kind registry, the delivery slots (§7.5, through
§7.6's guarded client), the ops check and the safety records' upload retry (Part 03 §3.11.1; M4c.5a), and stops
cleanly on SIGTERM or SIGINT: running jobs and attempts are cancelled, and their leases lapse to the reaper of
whichever worker runs next.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from pathlib import Path
from typing import Any

from psycopg_pool import AsyncConnectionPool

from es.config.secrets import SecretFiles, SecretMissingError, database_conninfo
from es.config.settings import Settings, SettingsError
from es.config.sources import SourcesConfigError, check_sources, load_sources
from es.monitors.cursor import load_cursor_key
from es.monitors.deliveries import DeliveryRunner
from es.monitors.guarded import GuardedClient
from es.monitors.secrets import load_master
from es.obs.ops_alert import install_alert_bridge
from es.ops.ops_check import OpsCheck
from es.shell.redaction import configure_logging
from es.shell.safety import mirror_pending
from es.worker.worker import DeliveriesFactory, Worker

# The bridge's throttle, in the container's writable layer: it survives a restart in place (a crash loop) and a stack
# stop and start, and a recreated container starts it empty (M4c.7y, ADR-096). Tests redirect it.
ALERT_STATE = Path("/tmp/es-ops-alert/worker.json")  # noqa: S108 (the container's own /tmp, one process)


def deliveries(files: SecretFiles) -> DeliveriesFactory:
    """The delivery slots over the worker's pool, with the worker's one guarded client (§7.6, I-16) and the two files
    it refuses to start without (§9.8): the webhook master, which signs, and ``cursor_key``, which seals a delivery's
    ``resume_after``."""
    master, cursor_key, client = load_master(files), load_cursor_key(files), GuardedClient()

    def build(pool: AsyncConnectionPool[Any]) -> DeliveryRunner:
        return DeliveryRunner(pool.connection, master, cursor_key, client)

    return build


async def mirror(pool: AsyncConnectionPool[Any]) -> None:
    """One pass of the safety records' upload retry (Part 03 §3.11.1; ``es.shell.safety.mirror_pending``)."""
    async with pool.connection() as conn:
        await mirror_pending(conn)


async def _serve(worker: Worker) -> None:
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, worker.stop)
    await worker.run()


def main() -> int:
    configure_logging("%(asctime)s %(levelname)s %(name)s %(message)s", level=logging.INFO)  # §8.4 redaction
    install_alert_bridge("worker", state=ALERT_STATE)  # every ALERT line also writes its ops.alert line (§9.11)
    try:
        settings = Settings.from_env()
        if settings.mode == "drill":  # Part 09 §9.10: a drill starts no worker (no ingest, no webhook, no upload)
            print("worker: not started in ES_MODE=drill (Part 09 §9.10)", file=sys.stderr)
            return 2
        check_sources(load_sources())  # §11.12: adapter 2 is refused until E-2 and E-5 exist
        files = SecretFiles.from_settings(settings)
        slots = deliveries(files)
    except (SettingsError, SourcesConfigError, SecretMissingError) as exc:
        print(f"worker: {exc}", file=sys.stderr)
        return 2
    # es_worker's password from its es-db file in production (Part 09 §9.8); none locally (the db trusts its network).
    worker = Worker(database_conninfo(settings, files), deliveries=slots, ops_check=OpsCheck().run, mirror=mirror)
    asyncio.run(_serve(worker))
    return 0


if __name__ == "__main__":
    sys.exit(main())
