"""M0.8's small parts: the §4.13 counters and the metrics registry, the port's helpers, the token shares, the
Episteme switch's start-up rule, and the import rule of §4.2 (REQ-A1-10, REQ-C3-17, REQ-C1-21, REQ-E1-15,
REQ-C3-01)."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest

from es.config.sources import EpistemeSettings, SourcesConfigError, check_sources, load_sources
from es.ingest.counters import GROUPS, KEYS, Counts
from es.ingest.embed import SPACE_1, token_shares
from es.obs.metrics import METRICS, MetricsRegistry
from es.sources.port import cursor_advances, next_seq

ROOT = Path(__file__).resolve().parents[2]


def test_the_counters_are_section_4_13s_keys_and_nothing_else() -> None:
    assert list(GROUPS) == ["reading", "pre-filter", "admission", "content", "rights", "dedup", "cost"]
    assert len(KEYS) == len(set(KEYS)) == 39 and "candidates" not in KEYS
    counts = Counts({"admitted": 2})
    counts.add(["admitted", "rung1"])
    assert counts.as_json() == {"admitted": 3, "rung1": 1}
    with pytest.raises(KeyError):
        counts.add({"candidates": 1})
    assert set(KEYS) <= set(METRICS.snapshot())  # every counter is exported under its own name


def test_the_registry_refuses_undeclared_names_and_decreases_and_renders_prometheus_text() -> None:
    registry = MetricsRegistry()
    registry.declare("admitted", "help")
    registry.declare("admitted", "help")
    with pytest.raises(ValueError, match="declared twice"):
        registry.declare("admitted", "other help")
    with pytest.raises(ValueError, match="metric name"):
        registry.declare("Bad-Name", "help")
    registry.add_all({"admitted": 3})
    with pytest.raises(KeyError):
        registry.add("candidates")
    with pytest.raises(ValueError, match="cannot decrease"):
        registry.add("admitted", -1)
    assert registry.render() == "# HELP admitted help\n# TYPE admitted counter\nadmitted 3\n"


def test_the_port_helpers() -> None:
    assert next_seq(None) == 0 and next_seq({"next_seq": 4096}) == 4096
    for bad in ({"next_seq": -1}, {"next_seq": True}, {"next_seq": "1"}):
        with pytest.raises(ValueError, match="next_seq"):
            next_seq(bad)
    a = {"month": "2026/01", "last_path": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131221012-00101.warc.gz"}
    b = {"month": "2026/01", "last_path": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131225537-00102.warc.gz"}
    assert cursor_advances(1, None, a) and cursor_advances(1, a, b) and not cursor_advances(1, b, a)
    assert cursor_advances(2, {"change_seq": 9}, {"change_seq": 10}) and not cursor_advances(
        2, {"change_seq": 10}, {"change_seq": 9}
    )


def test_token_shares_split_the_usage_in_proportion_and_sum_to_it() -> None:
    assert token_shares(100, [1, 1, 2]) == [25, 25, 50]
    assert token_shares(10, [1, 1, 1]) == [4, 3, 3] and sum(token_shares(997, [13, 400, 512, 7])) == 997
    assert token_shares(5, [0, 0]) == [3, 2]


def test_space_1_digest_is_the_five_fields_joined_by_line_feeds() -> None:
    joined = "voyage\nvoyage-4-lite\n1024\nfloat\ntitle\\n\\ndescription\\n\\nbody|cap=512|v1"
    assert SPACE_1.digest == hashlib.sha256(joined.encode()).digest()


def test_the_shipped_configuration_leaves_episteme_off() -> None:
    settings = load_sources()
    assert settings.enabled is False
    check_sources(settings)


def test_enabling_episteme_is_refused_without_e2_and_e5_or_on_a_hash_mismatch(tmp_path: Path) -> None:
    fixture = tmp_path / "e5.json"
    fixture.write_text('{"page": []}')
    digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
    for refused in (
        EpistemeSettings(enabled=True),
        EpistemeSettings(enabled=True, contract_version="e2-1"),
        EpistemeSettings(enabled=True, fixture_sha256=digest, fixture="e5.json"),
        EpistemeSettings(enabled=True, contract_version="e2-1", fixture_sha256="0" * 64, fixture="e5.json"),
        EpistemeSettings(enabled=True, contract_version="e2-1", fixture_sha256=digest, fixture="missing.json"),
    ):
        with pytest.raises(SourcesConfigError):
            check_sources(refused, root=tmp_path)
    check_sources(EpistemeSettings(True, "e2-1", digest, "e5.json"), root=tmp_path)


def test_the_configuration_reader_refuses_unknown_keys(tmp_path: Path) -> None:
    bad = tmp_path / "sources.toml"
    bad.write_text("[sources.episteme]\nenabled = true\ncontract = 'x'\n")
    with pytest.raises(SourcesConfigError):
        load_sources(bad)
    bad.write_text("[sources.episteme]\nenabled = 'yes'\n")
    with pytest.raises(SourcesConfigError):
        load_sources(bad)


def test_the_worker_refuses_to_start_with_episteme_enabled_and_no_fixture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import es.worker.__main__ as worker_main

    monkeypatch.setenv("ES_DATABASE_URL", "postgresql://es_owner@127.0.0.1/es")
    monkeypatch.setattr(worker_main, "ALERT_STATE", tmp_path / "alert-state.json")  # never the real path (M4c.7y)
    monkeypatch.setattr(worker_main, "load_sources", lambda: EpistemeSettings(True, "e2-1", "0" * 64, "none.json"))
    assert worker_main.main() == 2 and "sources.episteme" in capsys.readouterr().err


def test_no_module_of_es_ingest_imports_the_ccnews_adapter_or_warc_or_html_parsers() -> None:
    """§4.2: everything that knows about WARC or HTML is in the adapter; es/ingest/ is shared."""
    for path in sorted((ROOT / "es" / "ingest").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith(("warcio", "lxml", "es.sources.ccnews")), f"{path.name} imports {name}"
