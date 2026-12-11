"""``eval-replay``'s materialize step, the job's only network step (spec Part 10 §10.12 "Materialize"; REQ-D3-22;
M1.10). Selected by the ``eval-replay`` job (and locally by ``make eval-replay-materialize``).

Each record of the CI slice (``eval/fixtures/ci/slice.json``) is read from Common Crawl by one ranged read of S1's
manifest location, only to ``data.commoncrawl.org`` through the archive client and its host bucket (Part 04 §4.3's
rate), verified against its payload SHA-256 and kept in the copy cache outside the repository (97 days a copy from its
fetch, Q-57). The text never reaches the repository (I-6). The cache directory is the user cache's ``eval-replay``,
which the workflow saves under the month key on ``main`` only.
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
    total, fetched = replay.materialize_slice(client_from_env(), cache)
    _sliced, _header, entries = replay._slice_and_rows()
    for path in entries:
        for entry in entries[path]:
            assert read(cache, entry).offset == entry.offset  # cached, unexpired, its digest checked again
    print(f"eval-replay materialize: {total} records, {fetched} fetched now")
