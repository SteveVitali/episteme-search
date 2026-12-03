"""M0.7's fixture pages as S4 observes them: each response member of ``dedup.warc.gz`` at its manifest offset, parsed
by M0.5's reader (``parse_member``) and observed in process by M0.6's S4 (``observe``), no network."""

from __future__ import annotations

import json
from functools import cache

from es.sources.ccnews.observe import observe
from es.sources.ccnews.reader import parse_member
from es.sources.ccnews.records import Extracted, from_capture
from tests.support.warcgen import DEDUP_FILES, FIXTURES, MANIFEST

__all__ = ["DEDUP_PATH", "dedup_observed"]

DEDUP_PATH = DEDUP_FILES["dedup.warc.gz"]


@cache
def dedup_observed() -> dict[str, Extracted]:
    """Every page of the dedup file by key, observed (``source_seq`` = its position)."""
    data = (FIXTURES / "warc" / "dedup.warc.gz").read_bytes()
    entries = json.loads((FIXTURES / MANIFEST).read_text())["files"]["warc/dedup.warc.gz"]["records"]
    out: dict[str, Extracted] = {}
    for seq, entry in enumerate(e for e in entries if e["type"] == "response"):
        member = data[entry["offset"] : entry["offset"] + entry["length"]]
        capture = parse_member(DEDUP_PATH, entry["offset"], member)
        assert capture is not None, entry
        observed = observe(from_capture(capture, seq))
        assert isinstance(observed, Extracted), entry
        out[entry["page"]] = observed
    return out
