"""M1.9's fixes to M1.8b's S1 tools (ADR-028): the sampled re-materialization and the extract service's socket.

Re-reading every record of S1 would copy the whole snapshot into the 97-day store, so REQ-D3-01's check on the build
machine reads a seeded sample; the build machine reaches the extract service at a path of its own.
"""

from __future__ import annotations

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
