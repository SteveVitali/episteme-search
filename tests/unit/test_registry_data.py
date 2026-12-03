"""Registry files and the load refusals (es.registry.data; M0.4 AC 1, 3, 4; REQ-A2-01, REQ-A2-07, REQ-C1-10,
REQ-C3-21).

The real registry is tested by round-tripping its rows (§11.4.4); expected counts are derived from the source file,
except the spec's own measured constants (439 rows, 426 in scope, 64 CCBot rows), which the frozen research file
fixes (Q-51).
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from es.domain.rights import RightsClass
from es.registry import data
from es.registry.data import CurrentOutlet, RegistryRefusedError

RESEARCH_CSV = Path(__file__).resolve().parents[2] / "docs" / "research" / "data" / "us-outlets.csv"


def raw_rows(path: Path) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"), newline="")))


def test_version_1_is_the_research_file_byte_for_byte() -> None:
    assert data.registry_path(1).read_bytes() == RESEARCH_CSV.read_bytes()


def test_version_1_round_trips_every_row() -> None:
    registry = data.read_registry(1)
    raw = raw_rows(data.registry_path(1))
    assert len(registry.rows) == len(raw) == 439
    assert len(registry.in_scope_domains) == 426
    for row, src in zip(registry.rows, raw, strict=True):
        assert row.domain == src["domain"]
        assert row.name == src["outlet_name"]
        assert row.scope.value == src["scope"]
        assert row.language == src["language"]
        assert row.in_scope is (src["in_scope"] == "yes")
        assert row.exclusion_reason == (src["exclusion_reason"] or None)
        assert row.entry_source == src["entry_source"]
        assert row.explicit_class.value == src["rights_class"]
        assert row.rights_class.value == src["rights_class"]  # evidence never tightens a row of version 1 further
        assert row.rights_evidence == src["rights_evidence"]
        assert row.robots_state == (src["robots_state"] or None)
        assert (row.robots_checked_at.isoformat().replace("+00:00", "Z") if row.robots_checked_at else "") == src[
            "robots_checked_at"
        ]
        assert row.ccbot_disallowed == (src["ccbot_disallowed"] or None)
        assert ";".join(row.ai_crawlers_disallowed) == src["ai_crawlers_disallowed"]
        assert row.content_signal == (src["content_signal"] or None)
        assert row.rsl_license == (src["rsl_license"] or None)


def test_crawl_blocked_is_true_exactly_when_ccbot_is_disallowed() -> None:
    registry = data.read_registry(1)
    assert all(r.crawl_blocked is (r.ccbot_disallowed == "yes") for r in registry.rows)
    assert sum(r.crawl_blocked for r in registry.rows) == 64
    assert sum(r.crawl_blocked and r.in_scope for r in registry.rows) == 61


def test_registry_evidence_only_tightens_a_row() -> None:
    for row in (*data.read_registry(1).rows, *data.read_registry(2).rows):
        if row.explicit_class is RightsClass.METADATA_ONLY:
            assert row.rights_class is RightsClass.METADATA_ONLY
    loose = data.read_registry(1).by_domain()["theatlantic.com"]
    assert loose.content_signal and "ai-input=no" in loose.content_signal
    assert loose.rights_class is RightsClass.METADATA_ONLY


def test_version_2_adds_one_denylist_row_and_changes_nothing_else() -> None:
    v1, v2 = data.read_registry(1), data.read_registry(2)
    added = set(v2.by_domain()) - set(v1.by_domain())
    assert added == {"marketbeat.com"}
    assert set(v1.by_domain()) <= set(v2.by_domain())
    assert all(v2.by_domain()[d] == r for d, r in v1.by_domain().items())
    assert not v2.by_domain()["marketbeat.com"].in_scope
    assert v2.in_scope_domains == v1.in_scope_domains
    assert len(v2.in_scope_domains) == 426
    lines1 = data.registry_path(1).read_bytes().split(b"\r\n")
    lines2 = data.registry_path(2).read_bytes().split(b"\r\n")
    assert [ln for ln in lines2 if ln not in lines1] == [ln for ln in lines2 if ln.startswith(b"marketbeat.com,")]


# ---- refusal 1: the whole file -------------------------------------------------------------------------------------


def _file(rows: list[dict[str, str]], header: tuple[str, ...] = data.COLUMNS) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=header, lineterminator="\r\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def _v1_rows() -> list[dict[str, str]]:
    return raw_rows(data.registry_path(1))


def _baseline() -> frozenset[str]:
    return data.read_registry(1).in_scope_domains


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda r: r[5].update(rights_class=""), "no explicit rights_class"),
        (lambda r: r[5].update(rights_class="fulltext_ok"), "no explicit rights_class"),
        (lambda r: r[5].update(scope="regional"), "unknown scope"),
        (lambda r: r[5].update(in_scope=""), "in_scope must be yes or no"),
        (lambda r: r.append(dict(r[7])), "duplicate domain"),
        (lambda r: r[7].update(domain=r[7]["domain"].upper()), "lower case"),
        (lambda r: r[7].update(domain=r[7]["domain"] + "."), "lower case"),
        (lambda r: r.append(dict(r[7], domain="new-outlet.example")), "not in scope in version 1"),
        (lambda r: r[0].update(robots_checked_at="2026-12-01T17:40:56"), "no time zone"),
    ],
)
def test_the_loader_refuses_the_whole_file(mutate, reason: str) -> None:  # type: ignore[no-untyped-def]
    rows = _v1_rows()
    mutate(rows)
    with pytest.raises(RegistryRefusedError, match=reason) as refused:
        data.parse_registry(_file(rows), 3, baseline_in_scope=_baseline())
    assert len(refused.value.problems) == 1


def test_a_wrong_header_or_a_short_row_refuses_the_file() -> None:
    rows = _v1_rows()
    with pytest.raises(RegistryRefusedError, match="header"):
        data.parse_registry(_file(rows, data.COLUMNS[:-1]), 3, baseline_in_scope=_baseline())
    short = data.registry_path(1).read_bytes().decode().split("\r\n")
    short[4] = ",".join(short[4].split(",")[:5])
    with pytest.raises(RegistryRefusedError, match="wrong number of fields"):
        data.parse_registry("\r\n".join(short).encode(), 3, baseline_in_scope=_baseline())


def test_a_new_out_of_scope_domain_is_accepted() -> None:
    rows = [*_v1_rows(), dict(_v1_rows()[0], domain="another-aggregator.example", in_scope="no")]
    parsed = data.parse_registry(_file(rows), 3, baseline_in_scope=_baseline())
    assert "another-aggregator.example" in parsed.by_domain()


# ---- refusal 2: a loosening row ------------------------------------------------------------------------------------


def _current(registry: data.RegistryFile) -> dict[str, CurrentOutlet]:
    return {r.domain: CurrentOutlet(r.domain, r.rights_class, r.in_scope) for r in registry.rows}


def test_a_loosening_row_is_refused() -> None:
    current = _current(data.read_registry(2))
    rows = _v1_rows()
    for r in rows:
        if r["domain"] == "theatlantic.com":
            r.update(rights_class="llm_input_ok", content_signal="")
        if r["domain"] == "headtopics.com":
            r.update(in_scope="yes")
    loosened = data.parse_registry(_file(rows), 3, baseline_in_scope=None)
    with pytest.raises(RegistryRefusedError) as refused:
        data.check_no_loosening(current, loosened)
    assert sorted(refused.value.problems) == [
        "headtopics.com: loosens in_scope from no to yes",
        "theatlantic.com: loosens metadata_only to llm_input_ok",
    ]


def test_evidence_alone_cannot_be_loosened_by_dropping_the_explicit_class() -> None:
    rows = _v1_rows()
    for r in rows:
        if r["domain"] == "theatlantic.com":
            r.update(rights_class="llm_input_ok")  # the robots evidence still says ai-input=no
    parsed = data.parse_registry(_file(rows), 3, baseline_in_scope=_baseline())
    assert parsed.by_domain()["theatlantic.com"].rights_class is RightsClass.METADATA_ONLY
    data.check_no_loosening(_current(data.read_registry(1)), parsed)  # not a loosening: nothing changes


def test_tightening_rows_are_accepted() -> None:
    rows = _v1_rows()
    for r in rows:
        if r["domain"] == "10news.com":
            r.update(rights_class="metadata_only", in_scope="no", ccbot_disallowed="yes")
    data.check_no_loosening(
        _current(data.read_registry(1)), data.parse_registry(_file(rows), 3, baseline_in_scope=None)
    )
