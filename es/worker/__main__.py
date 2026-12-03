"""``python -m es.worker``: the one worker process (spec Part 03 §3.8; the command both Compose files name).

It reads ``ES_DATABASE_URL`` (``es.config.Settings``), runs the resident loops with the production kind registry, and
stops cleanly on SIGTERM or SIGINT: running jobs are cancelled, and their leases lapse to the reaper of whichever
worker runs next.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from es.config.settings import Settings, SettingsError
from es.worker.worker import Worker


async def _serve(worker: Worker) -> None:
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, worker.stop)
    await worker.run()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stderr)
    try:
        settings = Settings.from_env()
    except SettingsError as exc:
        print(f"worker: {exc}", file=sys.stderr)
        return 2
    asyncio.run(_serve(Worker(settings.database_url)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
