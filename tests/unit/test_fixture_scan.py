"""The repository scan of REQ-E1-05 (spec §11.4.4; M0.5 AC 7): no WARC payload in ``tests/`` or ``eval/`` outside
the generator's manifest."""

from __future__ import annotations

import gzip
import io
import shutil
from pathlib import Path

from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from tests.support.warcgen import FIXTURES, MANIFEST
from tests.support.warcscan import scan

ROOT = Path(__file__).resolve().parents[2]


def _stray_warc(*, gz: bool, record_type: str = "response") -> bytes:
    buffer = io.BytesIO()
    writer = WARCWriter(buffer, gzip=gz)
    http = StatusAndHeaders("200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1")
    body = b"<p>not from the generator</p>"
    record = writer.create_warc_record(
        "https://stray.example/x",
        record_type,
        payload=io.BytesIO(body),
        length=len(body),
        http_headers=http if record_type == "response" else None,
    )
    writer.write_record(record)
    return buffer.getvalue()


def test_the_repository_holds_no_warc_payload_outside_the_manifest() -> None:
    assert scan(ROOT) == []


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "tests" / "fixtures" / "warc").mkdir(parents=True)
    shutil.copy(FIXTURES / MANIFEST, tmp_path / "tests" / "fixtures" / "warc" / "MANIFEST.json")
    shutil.copy(FIXTURES / "warc" / "corrupt.warc.gz", tmp_path / "tests" / "fixtures" / "warc" / "corrupt.warc.gz")
    return tmp_path


def test_a_stray_warc_is_found_whatever_its_name_or_place(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "eval" / "golden").mkdir(parents=True)
    (root / "eval" / "golden" / "page.bin").write_bytes(_stray_warc(gz=True))  # gzip WARC under another name
    (root / "tests" / "notes.txt").write_bytes(_stray_warc(gz=False))  # a plain WARC
    findings = scan(root)
    assert sorted((f.path, f.target_uri) for f in findings) == [
        ("eval/golden/page.bin", "https://stray.example/x"),
        ("tests/notes.txt", "https://stray.example/x"),
    ]


def test_a_page_in_any_record_type_is_found(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    for kind in ("resource", "conversion", "metadata"):
        (root / "tests" / f"{kind}.warc").write_bytes(_stray_warc(gz=False, record_type=kind))
    assert sorted(f.path for f in scan(root)) == ["tests/conversion.warc", "tests/metadata.warc", "tests/resource.warc"]


def test_a_stray_record_after_a_damaged_member_is_still_found(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    corrupt = (FIXTURES / "warc" / "corrupt.warc.gz").read_bytes()
    (root / "tests" / "fixtures" / "warc" / "corrupt.warc.gz").write_bytes(corrupt + _stray_warc(gz=True))
    assert [f.target_uri for f in scan(root)] == ["https://stray.example/x"]


def test_a_generated_file_and_a_plain_gzip_are_not_findings(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "tests" / "listing.gz").write_bytes(gzip.compress(b"crawl-data/CC-NEWS/2026/01/x\n"))
    assert scan(root) == []
