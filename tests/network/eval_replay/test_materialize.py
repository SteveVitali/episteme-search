"""``eval-replay``'s materialization, checked in full (spec Part 10 §10.12 "Materialize"; REQ-D3-22; M1.10). Run
locally by ``make eval-replay-materialize``: every record must be fetched and verified, and the first error fails it.
The job's network step is ``es-eval replay materialize`` (M1.10a, ADR-040), the same reads made resumable: it fetches
only the missing records and stops itself at an in-step deadline, saving its progress for the next run on ``main``.

Each record of the CI slice (``eval/fixtures/ci/slice.json``) is read from Common Crawl by one ranged read of S1's
manifest location, only to ``data.commoncrawl.org`` through the archive client and its host bucket (Part 04 §4.3's
rate), verified against its payload SHA-256 and kept in the copy cache outside the repository (97 days a copy from its
fetch, Q-57). The text never reaches the repository (I-6). The cache directory is the user cache's ``eval-replay``,
which the workflow saves on ``main`` only (a run-unique partial key, or the month key once complete).
"""

from __future__ import annotations

import pytest
from es_eval import replay

from es.ops.copy_cache import CopyCache, default_cache_dir
from es.sources.ccnews.locator import read
from tests.support.known_item import client_from_env

pytestmark = pytest.mark.network


def test_every_slice_record_is_materialized_and_verified() -> None:
    cache = CopyCache(default_cache_dir(replay.CACHE_NAME))
    with client_from_env() as client:  # its pooled connection closed here, not by the collector (ADR-089)
        total, fetched = replay.materialize_slice(client, cache)
    _sliced, _header, entries = replay._slice_and_rows()
    for path in entries:
        for entry in entries[path]:
            assert read(cache, entry).offset == entry.offset  # cached, unexpired, its digest checked again
    print(f"eval-replay materialize: {total} records, {fetched} fetched now")
