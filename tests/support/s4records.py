"""S4's fixture records as M0.5's reader reads them: each gzip member of ``extract.warc.gz`` at its manifest offset,
parsed by ``es.sources.ccnews.reader.parse_member`` (no network; the fixture server is the pipeline tests')."""

from __future__ import annotations

import json
from functools import cache

from es.sources.ccnews.reader import parse_member
from es.sources.ccnews.records import RecordInput, from_capture
from tests.support.warcgen import FIXTURES, MANIFEST, S4_FILES

__all__ = ["S4_PATH", "s4_records"]

S4_PATH = S4_FILES["extract.warc.gz"]


@cache
def s4_records() -> dict[str, RecordInput]:
    """Every response record of the S4 file, by page key, in file order (``source_seq`` = position)."""
    data = (FIXTURES / "warc" / "extract.warc.gz").read_bytes()
    entries = json.loads((FIXTURES / MANIFEST).read_text())["files"]["warc/extract.warc.gz"]["records"]
    out: dict[str, RecordInput] = {}
    for seq, entry in enumerate(e for e in entries if e["type"] == "response"):
        member = data[entry["offset"] : entry["offset"] + entry["length"]]
        capture = parse_member(S4_PATH, entry["offset"], member)
        assert capture is not None, entry
        out[entry["page"]] = from_capture(capture, seq)
    return out
