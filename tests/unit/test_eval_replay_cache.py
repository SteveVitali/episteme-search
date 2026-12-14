"""`eval-replay`'s Actions cache across UTC months (M1.10b, ADR-042): the month arithmetic, the seed window, the
admission horizon and the key grammar (AC-1), and the deletion plan with its command over a fake transport (AC-9).

Every instant here is synthetic: fixture instants for the pure functions, not recorded events."""

from __future__ import annotations

import ast
import http.client
import json
import subprocess
import sys
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from ops.ci import eval_replay_cache as m
from tests.support.pins import REPO_ROOT

MODULE = REPO_ROOT / "ops" / "ci" / "eval_replay_cache.py"
MANIFEST = "4c42117c5ab8117b"
VID = "trafilatura-2.0.0-default-v1"
OLD = "0123456789abcdef"  # another manifest: another tuple


def at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def key(month: str, run: int | None = None, manifest: str = MANIFEST) -> str:
    base = f"eval-replay-{manifest}-{VID}-{month}"
    return base if run is None else f"{base}-partial-{run}-1"


# ---- AC-1: months, the window, the horizon --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("instant", "month", "previous"),
    [
        ("2027-01-01T00:00:00Z", "2027-01", "2026-12"),
        ("2027-01-31T23:59:59Z", "2027-01", "2026-12"),
        ("2026-12-14T00:00:00Z", "2026-12", "2026-11"),
        ("2027-03-15T12:00:00Z", "2027-03", "2027-02"),
    ],
)
def test_the_month_and_the_previous_month_of_an_instant(instant: str, month: str, previous: str) -> None:
    assert m.month_of(at(instant)) == month
    assert m.previous_month(month) == previous
    assert m.next_month(previous) == month
    assert m.seed_key(key(month)) == key(previous)  # the same manifest hash and extraction_vid; only the month differs


def test_the_seed_window_is_the_first_seven_days_of_a_month() -> None:
    assert timedelta(days=7) == m.SEED_WINDOW
    assert m.seed_allowed(at("2027-01-01T00:00:00Z"))
    assert m.seed_allowed(at("2027-01-07T23:59:59Z"))
    assert not m.seed_allowed(at("2027-01-08T00:00:00Z"))
    assert not m.seed_allowed(at("2026-12-31T23:59:59Z"))
    with pytest.raises(ValueError, match="timezone-aware"):
        m.seed_allowed(datetime(2027, 1, 1))  # noqa: DTZ001 -- the refusal under test


@pytest.mark.parametrize(
    ("month", "horizon"),
    [
        ("2026-12", "2027-01-11T00:00:00Z"),
        ("2027-01", "2027-02-11T00:00:00Z"),
        ("2027-02", "2027-03-11T00:00:00Z"),
        ("2027-03", "2027-04-11T00:00:00Z"),
    ],
)
def test_the_horizon_is_the_next_month_plus_window_cadence_and_margin(month: str, horizon: str) -> None:
    assert (timedelta(days=1), timedelta(days=2)) == (m.DELETION_CADENCE, m.DELETION_MARGIN)
    assert m.horizon(month) == at(horizon)


def test_every_hour_the_seed_window_is_open_falls_before_the_previous_month_s_horizon() -> None:
    """The fail-safe: a seed is restored only while its month's horizon is still ahead (2026-12 to 2028-12)."""
    instant, end, opened = at("2026-12-01T00:00:00Z"), at("2029-01-01T00:00:00Z"), 0
    while instant < end:
        if m.seed_allowed(instant):
            opened += 1
            assert instant < m.horizon(m.previous_month(m.month_of(instant))), instant
        instant += timedelta(hours=1)
    assert opened == 25 * 7 * 24


def test_the_key_grammar_round_trips_and_refuses_what_it_does_not_name() -> None:
    month_key = m.month_key("4c42117c5ab8117b" + "0" * 48, "trafilatura-2.0.0/default-v1", "2026-12")
    assert month_key == key("2026-12")
    assert m.parse_key(month_key) == m.Key(MANIFEST, VID, "2026-12")
    partial = m.parse_key(key("2026-12", 49402368447))
    assert partial is not None and partial.partial and partial.month_key == month_key and partial.run == 49402368447
    for bad in ("setup-uv-2-x", "eval-replay-", key("2026-13"), key("2026-12") + "-x", "eval-replay-XYZ-v-2026-12",
                key("2026-12").replace("-2026-12", "-2026-12\n::error::x")):  # fmt: skip
        assert m.parse_key(bad) is None, bad
    ambiguous = m.parse_key(f"eval-replay-{MANIFEST}-v1-2026-12-partial-1234-10")  # never vid `v1-2026-12-partial`
    assert ambiguous == m.Key(MANIFEST, "v1", "2026-12", 1234, 10)
    with pytest.raises(ValueError, match="YYYY-MM"):
        m.month_key("ab" * 32, "v", "2026-12-11")
    with pytest.raises(ValueError, match="no month key"):
        m.seed_key(key("2026-12", 5))


# ---- AC-9: the deletion plan ----------------------------------------------------------------------------------------

_ids = iter(range(1, 10_000))


def entry(k: str, created: str, ref: str = m.MAIN) -> m.CacheEntry:
    return m.CacheEntry(next(_ids), k, ref, at(created))


def deleted(entries: list[m.CacheEntry], now: str, current: str = "") -> set[tuple[str, str]]:
    return {(d.entry.key, d.entry.ref) for d in m.plan(entries, at(now), current).deletions}


def keys_of(entries: list[m.CacheEntry], *which: int) -> set[tuple[str, str]]:
    return {(entries[i].key, entries[i].ref) for i in which}


DEC_PARTIALS = [
    entry(key("2026-12", 1), "2026-12-14T19:02:29Z"),
    entry(key("2026-12", 2), "2026-12-14T19:15:02Z"),
    entry(key("2026-12", 3), "2026-12-14T19:28:26Z"),
]
DEC_MONTH = entry(key("2026-12"), "2026-12-15T05:00:00Z")


def test_in_december_only_the_newest_partial_or_the_month_key_is_kept() -> None:
    assert deleted(DEC_PARTIALS, "2026-12-20T04:53:00Z") == keys_of(DEC_PARTIALS, 0, 1)
    with_month = [*DEC_PARTIALS, DEC_MONTH]
    assert deleted(with_month, "2026-12-20T04:53:00Z", key("2026-12")) == keys_of(with_month, 0, 1, 2)
    assert not m.plan(with_month, at("2026-12-20T04:53:00Z"), key("2026-12")).failed


def test_on_january_the_first_before_any_save_only_december_s_seed_readable_entry_is_kept() -> None:
    with_month = [*DEC_PARTIALS, DEC_MONTH]
    assert deleted(with_month, "2027-01-01T04:53:00Z", key("2027-01")) == keys_of(with_month, 0, 1, 2)
    assert deleted(DEC_PARTIALS, "2027-01-01T04:53:00Z", key("2027-01")) == keys_of(DEC_PARTIALS, 0, 1)


def test_once_january_s_month_key_is_saved_every_december_entry_and_january_partial_goes() -> None:
    jan = [entry(key("2027-01", 10), "2027-01-01T05:05:00Z"), entry(key("2027-01"), "2027-01-01T05:15:00Z")]
    entries = [*DEC_PARTIALS, DEC_MONTH, *jan]
    assert deleted(entries, "2027-01-01T05:20:00Z", key("2027-01")) == keys_of(entries, 0, 1, 2, 3, 4)
    # No current key, or one of December: the window is still open, so the seed-readable entry stays.
    for current in ("", key("2026-12"), key("2027-01", 10), "garbage"):
        assert (DEC_MONTH.key, m.MAIN) not in deleted(entries, "2027-01-01T05:20:00Z", current), current


def test_while_january_holds_only_partials_december_s_seed_stays_until_the_window_closes() -> None:
    jan = [entry(key("2027-01", 10), "2027-01-01T05:05:00Z"), entry(key("2027-01", 11), "2027-01-02T05:05:00Z")]
    entries = [*DEC_PARTIALS, DEC_MONTH, *jan]
    assert deleted(entries, "2027-01-03T04:53:00Z", key("2027-01")) == keys_of(entries, 0, 1, 2, 4)
    assert deleted(entries, "2027-01-07T23:59:59Z", key("2027-01")) == keys_of(entries, 0, 1, 2, 4)
    assert deleted(entries, "2027-01-08T00:00:00Z", key("2027-01")) == keys_of(entries, 0, 1, 2, 3, 4)
    closed = m.plan(entries, at("2027-01-08T00:00:00Z"), key("2027-01"))
    assert not closed.late and not closed.failed


def test_a_deletion_past_the_month_s_horizon_is_still_made_and_reported_late() -> None:
    entries = [*DEC_PARTIALS, DEC_MONTH]
    late = m.plan(entries, at("2027-01-20T04:53:00Z"), key("2027-01"))
    assert {d.entry.key for d in late.deletions} == {e.key for e in entries}
    assert all(d.late_past == at("2027-01-11T00:00:00Z") for d in late.deletions) and late.failed
    in_time = m.plan(entries, at("2027-01-10T23:59:59Z"), key("2027-01"))
    assert len(in_time.deletions) == len(entries) and not in_time.late and not in_time.failed


def test_in_march_december_and_january_go_late_and_february_s_seed_waits_for_the_window() -> None:
    jan = entry(key("2027-01"), "2027-01-01T05:15:00Z")
    feb = [entry(key("2027-02", 20), "2027-02-01T05:00:00Z"), entry(key("2027-02"), "2027-02-02T05:00:00Z")]
    entries = [DEC_MONTH, jan, *feb]
    result = m.plan(entries, at("2027-03-01T04:53:00Z"), key("2027-03"))
    assert {d.entry.key for d in result.deletions} == {DEC_MONTH.key, jan.key, feb[0].key}
    assert {d.entry.key for d in result.late} == {DEC_MONTH.key, jan.key} and result.failed
    assert (feb[1].key, m.MAIN) not in deleted(entries, "2027-03-07T23:59:59Z", key("2027-03"))
    assert (feb[1].key, m.MAIN) in deleted(entries, "2027-03-08T00:00:00Z", key("2027-03"))
    march = [*entries, entry(key("2027-03"), "2027-03-01T05:10:00Z")]
    assert (feb[1].key, m.MAIN) in deleted(march, "2027-03-01T05:20:00Z", key("2027-03"))


def test_an_old_tuple_follows_the_same_rules_and_other_caches_are_never_touched() -> None:
    old = [entry(key("2026-11", manifest=OLD), "2026-11-20T05:00:00Z"),
           entry(key("2026-12", 5, manifest=OLD), "2026-12-02T05:00:00Z"),
           entry(key("2026-12", 6, manifest=OLD), "2026-12-03T05:00:00Z")]  # fmt: skip
    uv = entry("setup-uv-2-x86_64-unknown-linux-gnu-3.14", "2026-12-01T00:00:00Z")
    entries = [*old, uv, DEC_MONTH]
    assert deleted(entries, "2026-12-20T04:53:00Z", key("2026-12")) == keys_of(entries, 0, 1)
    assert deleted(entries, "2027-01-02T04:53:00Z", key("2027-01")) == keys_of(entries, 0, 1)
    assert (uv.key, uv.ref) not in deleted(entries, "2027-03-01T04:53:00Z", key("2027-03"))


@pytest.mark.parametrize(
    "odd",
    ["eval-replay-not-a-key", key("2027-02"), key("2026-12") + "-partial-x-1"],
    ids=["unparsed", "future", "bad-partial"],
)
def test_a_key_the_plan_cannot_place_fails_on_main_and_warns_elsewhere(odd: str) -> None:
    on_main = m.plan([entry(odd, "2027-01-01T00:00:00Z"), *DEC_PARTIALS], at("2027-01-01T04:53:00Z"), key("2027-01"))
    assert on_main.failed and len(on_main.errors) == 1 and odd in on_main.errors[0]
    assert odd not in {d.entry.key for d in on_main.deletions}
    pr = m.plan([entry(odd, "2027-01-01T00:00:00Z", "refs/pull/9/merge")], at("2027-01-01T04:53:00Z"), key("2027-01"))
    assert not pr.failed and len(pr.warnings) == 1 and not pr.deletions


def test_other_refs_never_decide_what_main_keeps() -> None:
    pr = "refs/pull/40/merge"
    entries = [DEC_MONTH, entry(key("2027-01"), "2027-01-01T05:00:00Z", pr)]
    assert deleted(entries, "2027-01-01T05:20:00Z", key("2027-01")) == set()  # January complete only on a PR's ref
    newer_on_pr = [*DEC_PARTIALS, entry(key("2026-12", 99), "2026-12-15T00:00:00Z", pr)]
    assert deleted(newer_on_pr, "2026-12-20T04:53:00Z", key("2026-12")) == keys_of(newer_on_pr, 0, 1)
    # Earlier months' entries of another ref go under rule a, as main's do.
    stale = [DEC_MONTH, entry(key("2026-12", 98), "2026-12-15T00:00:00Z", pr)]
    assert deleted(stale, "2027-01-01T04:53:00Z", key("2027-01")) == keys_of(stale, 1)


# ---- AC-9: the command over a fake transport -------------------------------------------------------------------------


class FakeGitHub:
    """GitHub's caches list (paged) and delete by id; ``fail`` maps an id to the status its delete answers."""

    def __init__(self, entries: list[m.CacheEntry], fail: dict[int, int] | None = None) -> None:
        self.entries = {e.id: e for e in entries}
        self.fail = fail or {}
        self.calls: list[tuple[str, str]] = []

    def __call__(self, method: str, url: str) -> tuple[int, Any]:
        self.calls.append((method, url))
        parts = urlparse(url)
        assert (parts.scheme, parts.netloc) == ("https", "api.github.com")
        if method == "GET":
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            assert query["key"] == "eval-replay-" and query["sort"] == "created_at" and query["direction"] == "asc"
            size, page = int(query["per_page"]), int(query["page"])
            items = sorted(self.entries.values(), key=lambda e: e.created_at)[(page - 1) * size : page * size]
            caches = [{"id": e.id, "key": e.key, "ref": e.ref, "version": "v", "size_in_bytes": 1,
                       "created_at": e.created_at.isoformat().replace("+00:00", "Z"),
                       "last_accessed_at": e.created_at.isoformat().replace("+00:00", "Z")} for e in items]  # fmt: skip
            return 200, {"total_count": len(self.entries), "actions_caches": caches}
        assert method == "DELETE"
        cache_id = int(parts.path.rsplit("/", 1)[1])
        if cache_id in self.fail:
            if self.fail[cache_id] == 404:  # deleted by someone else between the list and the delete
                self.entries.pop(cache_id)
            return self.fail[cache_id], None
        if self.entries.pop(cache_id, None) is None:
            return 404, None
        return 204, None


def test_the_command_pages_deletes_by_id_and_reports(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(m, "PER_PAGE", 2)
    many = [entry(key("2026-12", 100 + i), f"2026-12-14T{10 + i:02d}:00:00Z") for i in range(5)]
    github = FakeGitHub(many)
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv(m.KEY_ENV, key("2026-12"))
    assert m.main(["--repo", "owner/name"], now=at("2026-12-20T04:53:00Z"), send=github) == 0
    gets = [u for verb, u in github.calls if verb == "GET"]
    assert len(gets) == 3  # 2 + 2 + 1: every page read
    assert [e.key for e in github.entries.values()] == [many[-1].key]  # the newest partial is kept
    out = capsys.readouterr().out
    assert out.count("::notice title=eval-replay cache::deleted ") == 4
    assert "**4** deleted of 4 planned" in summary.read_text(encoding="utf-8")


def test_a_404_is_done_and_a_500_still_tries_the_rest_and_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entries = [*DEC_PARTIALS, entry(key("2026-12", 4), "2026-12-14T20:00:00Z")]
    github = FakeGitHub(entries, fail={entries[0].id: 404, entries[1].id: 500})
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv(m.KEY_ENV, "")
    assert m.main(["--repo", "owner/name"], now=at("2026-12-20T04:53:00Z"), send=github) == 1
    deletes = [u for verb, u in github.calls if verb == "DELETE"]
    assert len(deletes) == 3  # the 500 did not stop the third
    out = capsys.readouterr().out
    assert "(already gone)" in out and "delete failed, HTTP 500" in out
    assert [e.id for e in github.entries.values()] == [entries[1].id, entries[3].id]


def test_a_late_deletion_fails_the_command_after_deleting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    github = FakeGitHub([DEC_MONTH])
    monkeypatch.setenv(m.KEY_ENV, key("2027-01"))
    assert m.main(["--repo", "owner/name"], now=at("2027-01-20T04:53:00Z"), send=github) == 1
    assert not github.entries
    assert "deleted late: past its month's horizon 2027-01-11T00:00:00Z" in capsys.readouterr().out


def test_an_untrusted_key_reads_as_empty_and_the_token_is_never_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    github = FakeGitHub([DEC_MONTH, entry(key("2027-01"), "2027-01-01T05:15:00Z")])
    monkeypatch.setenv(m.KEY_ENV, key("2027-01") + "\n::error::planted")
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_" + "x" * 36)
    assert m.main(["--repo", "owner/name"], now=at("2027-01-01T05:20:00Z"), send=github) == 0
    out = capsys.readouterr().out
    assert DEC_MONTH.id in github.entries  # the planted key reads as empty: the window still keeps December's seed
    assert "planted" not in out and "ghs_" not in out and "run key none" in out
    assert m.main(["--repo", "not a repo"], now=at("2027-01-01T05:20:00Z"), send=github) == 2


class _Response:
    def __init__(self, status: int, body: Any = None) -> None:
        self.status, self.body = status, body

    def read(self) -> bytes:
        return b"" if self.body is None else json.dumps(self.body).encode()

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def test_the_command_sends_only_to_the_api_with_the_environment_s_token_and_never_prints_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-9: end to end through the real transport (its opener stubbed): the token comes from the environment, goes
    only in the Authorization header to api.github.com, and is never printed; a redirect is never followed."""
    token = "ghs_" + "t" * 36
    github = FakeGitHub([*DEC_PARTIALS])
    seen: list[tuple[str, str, str | None, float]] = []

    def open_(request: Any, timeout: float) -> _Response:
        seen.append((request.get_method(), request.full_url, request.get_header("Authorization"), timeout))
        status, body = github(request.get_method(), request.full_url)
        return _Response(status, body)

    monkeypatch.setattr(m._OPENER, "open", open_)
    monkeypatch.setenv("GITHUB_TOKEN", token)
    monkeypatch.setenv(m.KEY_ENV, "")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert m.main(["--repo", "owner/name"], now=at("2026-12-20T04:53:00Z")) == 0
    assert {urlparse(url).netloc for _v, url, _a, _t in seen} == {"api.github.com"}
    assert all(auth == f"Bearer {token}" and timeout == 30 for _v, _u, auth, timeout in seen)
    assert [v for v, *_ in seen].count("DELETE") == 2
    assert token not in capsys.readouterr().out
    send = m.github_transport(token)
    with pytest.raises(ValueError, match="non-GitHub-API"):
        send("DELETE", "https://example.com/repos/o/n/actions/caches/1")
    assert any(
        isinstance(h, m._NoRedirect) for h in vars(m._OPENER)["handlers"]
    )  # no redirect carries the token elsewhere
    with pytest.raises(SystemExit):
        m.main(["--help"])


def test_a_failed_list_is_an_error_and_a_crashing_delete_does_not_stop_the_rest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(m.KEY_ENV, "")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert m.main(["--repo", "o/n"], now=at("2026-12-20T04:53:00Z"), send=lambda _m, _u: (500, None)) == 1
    assert "::error title=eval-replay cache::listing the caches failed" in capsys.readouterr().out
    github = FakeGitHub([*DEC_PARTIALS, entry(key("2026-12", 4), "2026-12-14T20:00:00Z")])

    def flaky(method: str, url: str) -> tuple[int, Any]:
        if method == "DELETE" and url.endswith(f"/{DEC_PARTIALS[0].id}"):
            raise http.client.IncompleteRead(b"")
        return github(method, url)

    assert m.main(["--repo", "o/n"], now=at("2026-12-20T04:53:00Z"), send=flaky) == 1
    assert [e.id for e in github.entries.values()] == [DEC_PARTIALS[0].id, github_last_id(github)]
    assert "delete failed, IncompleteRead" in capsys.readouterr().out


def github_last_id(github: FakeGitHub) -> int:
    return max(github.entries.values(), key=lambda e: e.created_at).id


def test_a_late_entry_whose_delete_failed_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(m.KEY_ENV, key("2027-01"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    github = FakeGitHub([DEC_MONTH], fail={DEC_MONTH.id: 500})
    assert m.main(["--repo", "o/n"], now=at("2027-01-20T04:53:00Z"), send=github) == 1
    out = capsys.readouterr().out
    assert "late, and its delete failed" in out and "deleted late" not in out


def test_without_a_token_the_command_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert m.main(["--repo", "owner/name"]) == 2


# ---- the module itself: the standard library, the runner's Python ----------------------------------------------------


def test_the_module_imports_only_the_standard_library_and_parses_as_python_3_12() -> None:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"), feature_version=(3, 12))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module is not None
            imported.add(node.module.split(".")[0])
    assert imported - {"__future__"} <= sys.stdlib_module_names, imported - sys.stdlib_module_names


def test_it_runs_as_a_script_in_isolated_mode() -> None:
    done = subprocess.run([sys.executable, "-I", str(MODULE), "--help"], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and "--repo" in done.stdout
