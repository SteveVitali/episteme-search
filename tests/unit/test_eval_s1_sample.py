"""M1.9's fixes to M1.8b's S1 tools (ADR-028): the sampled re-materialization and the extract service's socket.

Re-reading every record of S1 would copy the whole snapshot into the 97-day store, so REQ-D3-01's check on the build
machine reads a seeded sample; the build machine reaches the extract service at a path of its own.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from es_eval import cli, s1

from es.extract.service import DEFAULT_SOCKET

ROWS = [{"url_key": f"example.org/{i:03d}", "warc": "w", "offset": i} for i in range(50)]


def test_a_sample_is_seeded_ordered_and_drawn_from_the_rows() -> None:
    first = s1.sample_rows(list(reversed(ROWS)), 10, seed=7)
    assert first == s1.sample_rows(ROWS, 10, seed=7)  # the same seed, the same records, whatever the input order
    assert len(first) == 10
    assert [row["url_key"] for row in first] == sorted(row["url_key"] for row in first)
    assert all(row in ROWS for row in first)
    assert first != s1.sample_rows(ROWS, 10, seed=8)


def test_no_sample_or_a_sample_as_large_as_the_manifest_reads_every_record() -> None:
    assert s1.sample_rows(list(reversed(ROWS)), None, seed=0) == ROWS
    assert s1.sample_rows(ROWS, 50, seed=0) == ROWS
    assert s1.sample_rows(ROWS, 500, seed=0) == ROWS
    with pytest.raises(ValueError, match="at least one"):
        s1.sample_rows(ROWS, 0, seed=0)


def test_build_and_rematerialize_take_the_extract_socket_and_default_to_the_products() -> None:
    parser = cli._parser()
    build = ["s1", "build", "--dsn", "x", "--files", "f", "--env-file", "e", "--commit", "c", "--extraction-vid", "v",
             "--registry-version", "2", "--space-id", "1"]  # fmt: skip
    assert parser.parse_args(build).extract_socket == DEFAULT_SOCKET
    assert parser.parse_args([*build, "--extract-socket", "/srv/x.sock"]).extract_socket == Path("/srv/x.sock")
    remat = parser.parse_args(["s1", "rematerialize", "--sample", "200", "--seed", "3", "--extract-socket", "/s"])
    assert (remat.sample, remat.seed, remat.extract_socket) == (200, 3, Path("/s"))
    default = parser.parse_args(["s1", "rematerialize"])
    assert (default.sample, default.seed, default.extract_socket) == (None, 0, DEFAULT_SOCKET)


# ---- manifest parts (M1.9: S1's manifest is over the host's 100 MB a file; the eval/ text scan reads plain files) ----

HEADER = {"kind": "header", "schema": s1.MANIFEST_SCHEMA, "snapshot": "S1", "documents": len(ROWS)}


def test_a_manifest_that_fits_stays_one_file(tmp_path: Path) -> None:
    out = tmp_path / "s1.jsonl"
    assert s1.write_manifest_rows(out, HEADER, ROWS, part_rows=50) == HEADER
    assert sorted(p.name for p in tmp_path.iterdir()) == ["s1.jsonl"]
    assert s1.read_manifest(out) == (HEADER, ROWS)


def test_a_longer_manifest_is_its_header_and_plain_parts_read_back_whole(tmp_path: Path) -> None:
    out = tmp_path / "s1.jsonl"
    header = s1.write_manifest_rows(out, HEADER, ROWS, part_rows=20)
    assert [p["file"] for p in header["parts"]] == ["s1.part-000.jsonl", "s1.part-001.jsonl", "s1.part-002.jsonl"]
    assert [p["rows"] for p in header["parts"]] == [20, 20, 10]
    assert len(out.read_text(encoding="utf-8").splitlines()) == 1  # the header alone
    assert s1.read_manifest(out) == (header, ROWS)
    s1.write_manifest_rows(out, HEADER, ROWS[:5], part_rows=20)  # a rewrite that fits drops the old parts
    assert sorted(p.name for p in tmp_path.iterdir()) == ["s1.jsonl"]


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda d: (d / "s1.part-001.jsonl").write_text('{"url_key": "x"}\n', encoding="utf-8"), "sha256"),
        (lambda d: (d / "s1.part-002.jsonl").unlink(), "No such file"),
    ],
)
def test_a_damaged_or_missing_part_is_refused(tmp_path: Path, damage: object, message: str) -> None:
    out = tmp_path / "s1.jsonl"
    s1.write_manifest_rows(out, HEADER, ROWS, part_rows=20)
    damage(tmp_path)  # type: ignore[operator]
    with pytest.raises((ValueError, FileNotFoundError), match=message):
        s1.read_manifest(out)


def test_parts_whose_rows_differ_from_the_header_are_refused(tmp_path: Path) -> None:
    out = tmp_path / "s1.jsonl"
    s1.write_manifest_rows(out, {**HEADER, "documents": len(ROWS) + 1}, ROWS, part_rows=20)
    with pytest.raises(ValueError, match="the header says 51"):
        s1.read_manifest(out)


def test_a_single_file_manifest_short_of_its_documents_is_refused(tmp_path: Path) -> None:
    out = tmp_path / "s1.jsonl"
    s1.write_manifest_rows(out, HEADER, ROWS, part_rows=50)
    out.write_text("".join(out.read_text(encoding="utf-8").splitlines(keepends=True)[:-1]), encoding="utf-8")
    with pytest.raises(ValueError, match="49 rows, the header says 50"):
        s1.read_manifest(out)


def test_a_header_with_parts_and_rows_is_refused(tmp_path: Path) -> None:
    out = tmp_path / "s1.jsonl"
    s1.write_manifest_rows(out, HEADER, ROWS, part_rows=20)
    out.write_text(out.read_text(encoding="utf-8") + '{"url_key": "x"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="a header with parts holds no rows"):
        s1.read_manifest(out)


def test_a_part_whose_row_count_differs_from_its_entry_is_refused(tmp_path: Path) -> None:
    out = tmp_path / "s1.jsonl"
    header = s1.write_manifest_rows(out, HEADER, ROWS, part_rows=20)
    header["parts"][0]["rows"] = 19  # the sha256 still matches: only the count check can catch it
    out.write_text(json.dumps(header) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="20 rows, the header says 19"):
        s1.read_manifest(out)


def test_draw_takes_gs_k_and_gs_m_and_writes_each_to_its_own_default() -> None:
    from es_eval import commands

    parser = cli._parser()
    for set_name in ("gs-k", "gs-m"):
        parsed = parser.parse_args(["draw", set_name, "--dsn", "x", "--seed", "1"])
        assert (parsed.set, parsed.out) == (set_name, None)
    assert commands.draw_out("gs-k", None) == commands.REPO / "eval" / "golden" / "gs-k.jsonl"
    assert commands.draw_out("gs-m", None) == commands.REPO / "eval" / "reports" / "m1.9-gs-m-seeds.json"
    assert commands.draw_out("gs-m", Path("elsewhere/x.json")) == Path("elsewhere/x.json")
