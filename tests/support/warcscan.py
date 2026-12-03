"""The repository scan of REQ-E1-05 (spec §11.4.4): no WARC payload in ``tests/`` or ``eval/`` outside the generator's
manifest.

Every file under the scanned roots is read as raw bytes; a file is a WARC when it is a plain WARC (``WARC/1.``) or a
series of gzip members that open WARC records, whatever its name. Each record's payload (every type but ``warcinfo``:
a page can sit in a ``resource``, ``revisit``, ``conversion`` or ``metadata`` record too) is hashed and, when not
empty, must be one the manifest lists (``tests/fixtures/warc/MANIFEST.json``, written by ``tests/support/warcgen.py``).
A member that does not decode is skipped to the next gzip member, so a damaged fixture cannot hide the records after
it.
"""

from __future__ import annotations

import hashlib
import io
import json
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from warcio.archiveiterator import ArchiveIterator
from warcio.exceptions import ArchiveLoadFailed

__all__ = ["Finding", "manifest_payloads", "scan"]

_GZIP = b"\x1f\x8b\x08"
_SKIP_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})


@dataclass(frozen=True)
class Finding:
    path: str
    target_uri: str
    payload_sha256: str


def manifest_payloads(manifest: Path) -> frozenset[str]:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    return frozenset(
        record["payload_sha256"]
        for entry in data["files"].values()
        for record in entry.get("records", ())
        if "payload_sha256" in record
    )


def _members(data: bytes) -> Iterator[bytes]:
    """The decompressed bodies of the gzip members in ``data``; an undecodable member resumes at the next magic."""
    position = data.find(_GZIP)
    while 0 <= position < len(data):
        decoder = zlib.decompressobj(wbits=31)
        try:
            body = decoder.decompress(data[position:])
        except zlib.error:
            position = data.find(_GZIP, position + 1)
            continue
        if decoder.eof:
            yield body
            position = len(data) - len(decoder.unused_data)
            if decoder.unused_data and not decoder.unused_data.startswith(_GZIP):
                position = data.find(_GZIP, position)
        else:  # truncated
            position = data.find(_GZIP, position + 1)


def _warc_texts(data: bytes) -> Iterator[bytes]:
    if data.startswith(b"WARC/"):
        yield data
        return
    if not data.startswith(_GZIP):
        return
    for body in _members(data):
        if body.startswith(b"WARC/"):
            yield body


def _payloads(text: bytes) -> Iterator[tuple[str, str]]:
    try:
        for record in ArchiveIterator(io.BytesIO(text), check_digests=False):
            if record.rec_type == "warcinfo":  # the crawl's own fields, never a page
                continue
            payload = record.content_stream().read()
            if payload:  # response, resource, revisit, conversion, metadata, a request with a body
                yield record.rec_headers.get_header("WARC-Target-URI") or "", hashlib.sha256(payload).hexdigest()
    except ArchiveLoadFailed:
        return


def scan(root: Path, scanned: tuple[str, ...] = ("tests", "eval"), manifest: Path | None = None) -> list[Finding]:
    """Every non-empty record payload (any type but ``warcinfo``) under ``root/<scanned>`` that the manifest does not
    list."""
    known = manifest_payloads(manifest or root / "tests" / "fixtures" / "warc" / "MANIFEST.json")
    findings: list[Finding] = []
    for name in scanned:
        base = root / name
        if not base.is_dir():
            continue
        for directory, dirs, files in base.walk():
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
            for file in sorted(files):
                path = directory / file
                with path.open("rb") as handle:
                    head = handle.read(8)
                if not (head.startswith(b"WARC/") or head.startswith(_GZIP)):
                    continue
                for text in _warc_texts(path.read_bytes()):
                    for target, digest in _payloads(text):
                        if digest not in known:
                            findings.append(Finding(str(path.relative_to(root)), target, digest))
    return findings
