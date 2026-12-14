"""The CI workflow set (spec §11.6; REQ-E1-09, REQ-E1-10, REQ-D2-01, REQ-D3-21, REQ-D3-22; I-8): ci, images, nightly,
eval-replay."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.support.pins import REPO_ROOT

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
WORKFLOW_FILES = sorted(p.name for p in WORKFLOWS.glob("*.yml"))


@cache
def load(name: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    on = workflow.get("on", workflow.get(True))  # YAML 1.1 reads a bare `on` key as True
    assert isinstance(on, dict)
    return on


def steps(workflow: dict[str, Any], job: str) -> list[dict[str, Any]]:
    return workflow["jobs"][job]["steps"]  # type: ignore[no-any-return]


def make_targets(text: str) -> dict[str, list[str]]:
    targets: dict[str, list[str]] = {}
    for line in text.splitlines():
        match = re.match(r"^([a-z][a-z-]*):(?!=)\s*(.*)$", line)
        if match:
            targets[match.group(1)] = match.group(2).split()
    return targets


def expand(targets: dict[str, list[str]], name: str) -> list[str]:
    """A target's leaf prerequisites, in order (a target without prerequisites is its own leaf)."""
    prerequisites = targets[name]
    if not prerequisites:
        return [name]
    return [leaf for p in prerequisites for leaf in expand(targets, p)]


def test_the_workflow_set() -> None:
    assert {"ci.yml", "eval-replay.yml", "images.yml", "nightly.yml"} <= set(WORKFLOW_FILES)


@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_every_workflow_runs_on_ubuntu_24_04_and_cancels_superseded_runs(name: str) -> None:
    workflow = load(name)
    for job_id, job in workflow["jobs"].items():
        assert job["runs-on"] == "ubuntu-24.04", (name, job_id)
        assert job.get("timeout-minutes"), (name, job_id)
    concurrency = workflow["concurrency"]
    assert "github.ref" in concurrency["group"]
    if name == "eval-replay.yml":  # never cancelled on `main` (ADR-040); pull requests cancel, as everywhere
        assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    else:
        assert concurrency["cancel-in-progress"] is True


@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_no_workflow_holds_a_credential(name: str) -> None:
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    assert "secrets." not in text
    assert "id-token" not in text
    assert not re.search(r"GOOGLE_APPLICATION_CREDENTIALS|google-github-actions/auth|aws-actions|azure/login", text)
    assert not re.search(r"(?i)(api[_-]?key|password)\s*:", text)
    permissions = load(name)["permissions"]
    assert all(level == "read" for level in permissions.values()), permissions


@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_actions_are_pinned_by_commit(name: str) -> None:
    workflow = load(name)
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                # owner/repo[/sub-action]@<40-hex commit> (actions/cache/restore and /save are sub-actions)
                assert re.fullmatch(r"[\w.\-]+/[\w.\-]+(/[\w.\-]+)?@[0-9a-f]{40}", step["uses"]), step["uses"]


def test_no_edge_range_job() -> None:
    for name in WORKFLOW_FILES:
        assert "edge-range" not in name and "edge_range" not in name
        for job_id, job in load(name)["jobs"].items():
            label = f"{job_id} {job.get('name', '')}".lower()
            assert "edge-range" not in label and "edge_range" not in label and "edge range" not in label


# ---- ci.yml: the `test` job --------------------------------------------------------------------------------------


def test_ci_job_is_named_test_and_runs_on_every_pull_request_and_main_push() -> None:
    workflow = load("ci.yml")
    assert workflow["jobs"]["test"]["name"] == "test"
    on = triggers(workflow)
    assert "pull_request" in on and not (on["pull_request"] or {}).get("paths")
    assert on["push"]["branches"] == ["main"]


TEST_JOB_TARGETS = [
    "sync", "lock-check", "ruff", "mypy", "lint-harness", "migrations", "worksheet-check", "testdb", "pytest",
    "contract", "canary",
]  # fmt: skip


def test_ci_test_job_runs_the_section_11_6_list_through_make() -> None:
    run_lines = [s.get("run", "").strip() for s in steps(load("ci.yml"), "test")]
    ci_targets = [m.group(1) for line in run_lines if (m := re.fullmatch(r"make (\S+)", line))]
    assert ci_targets == TEST_JOB_TARGETS
    # `make test` runs the same list, in the same order, as the job (§11.4.1).
    targets = make_targets((REPO_ROOT / "Makefile").read_text(encoding="utf-8"))
    assert expand(targets, "test") == TEST_JOB_TARGETS
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    for command in ("$(UV) sync --locked", "$(UV) lock --check", "ruff check", "ruff format --check", "$(RUN) mypy",
                    "python -m tests.lint", "worksheet.py --check", "$(RUN) pytest",
                    "python -m tests.lint --rule migration", "pytest -q tests/unit/test_migration_files.py",
                    "python -m tests.support.pins", "fsync=off", "synchronous_commit=off", "full_page_writes=off",
                    "POSTGRES_USER=es_owner", "127.0.0.1:$(ES_TEST_DB_PORT)"):  # fmt: skip
        assert command in makefile, command
    assert "export ES_TEST_DSN" in makefile and "ES_TEST_DSN ?= postgresql://es_owner@127.0.0.1:" in makefile


def test_ci_docs_only_change_skips_every_work_step() -> None:
    job_steps = steps(load("ci.yml"), "test")
    classify = next(s for s in job_steps if s.get("id") == "scope")
    assert "ops/ci/docs_only.py" in classify["run"]
    after = job_steps[job_steps.index(classify) + 1 :]
    work = [s for s in after if "docs_only == 'true'" not in s.get("if", "")]
    assert work
    for step in work:
        assert step.get("if") == "steps.scope.outputs.docs_only != 'true'", step
    # A job-level condition would leave the required check "skipped"; step conditions let it report success.
    assert "if" not in load("ci.yml")["jobs"]["test"]


# ---- images.yml ----------------------------------------------------------------------------------------------------


def test_images_is_path_filtered_as_section_11_6_says() -> None:
    paths = set(triggers(load("images.yml"))["pull_request"]["paths"])
    assert {"Dockerfile", "docker/**", "uv.lock", "compose.yaml", "compose.prod.yaml", "ops/**"} <= paths
    assert "push" not in triggers(load("images.yml"))  # every merge to main joins at M4c.4


def test_images_builds_both_and_runs_the_image_tests() -> None:
    runs = "\n".join(s.get("run", "") for s in steps(load("images.yml"), "images"))
    assert "docker build" in runs and "--tag es-app:ci ." in runs
    assert "--file docker/db/Dockerfile" in runs
    assert "pytest -m image tests/images" in runs
    assert "docker push" not in runs


def test_images_migrates_and_runs_the_schema_tests_on_the_built_db() -> None:
    """§11.4.2 (O1): `images` migrates and runs the schema tests on the built db before it is pushed (M0.2)."""
    job = steps(load("images.yml"), "images")
    names = [s.get("name", "") for s in job]
    migrate = next(s for s in job if "migrate_and_gate" in s.get("run", ""))
    assert "es-app:ci python -m es.ops.migrate_and_gate" in " ".join(migrate["run"].split())
    assert "ES_DATABASE_URL=postgresql://es_owner@127.0.0.1:5432/es" in migrate["run"]
    schema = next(s for s in job if s.get("run", "").strip() == "uv run --no-sync pytest tests/db")
    assert schema["env"]["ES_TEST_DSN"].startswith("postgresql://es_owner@127.0.0.1:")
    start = next(s for s in job if s.get("name") == "Start db")
    assert "POSTGRES_USER=es_owner" in start["run"] and "es-db:ci" in start["run"]
    assert names.index("Start db") < job.index(migrate) < job.index(schema)


def test_images_wires_caddy_validate_and_nft_check() -> None:
    by_name = {s.get("name"): s for s in steps(load("images.yml"), "images")}
    assert "caddy validate" in by_name["caddy validate"]["run"]
    assert "hashFiles('ops/Caddyfile')" in by_name["caddy validate"]["if"]
    assert "nft --check" in by_name["nft -c"]["run"]
    assert "hashFiles(" in by_name["nft -c"]["if"]


def test_images_reruns_the_migrated_db_check_when_a_migration_changes() -> None:
    """M1.2a AC-10 (Appendix G "M1.2, M4c.5"): a migration runs as code on the pinned image before it lands."""
    paths = set(triggers(load("images.yml"))["pull_request"]["paths"])
    assert {"es/db/migrations/**", "tests/images/test_migrated_db.py"} <= paths


def test_images_reruns_the_extract_compose_test_when_the_sandbox_changes() -> None:
    """M0.6 AC 1: the extract container's Compose test runs in `images` (tests/images) when its code changes."""
    paths = set(triggers(load("images.yml"))["pull_request"]["paths"])
    assert {"es/extract/**", "es/sources/ccnews/**", "tests/images/test_extract_container.py"} <= paths
    assert (REPO_ROOT / "tests/images/test_extract_container.py").is_file()


# ---- extraction-gate.yml (§11.6; REQ-A3-28, REQ-C3-07) -----------------------------------------------------------


def test_extraction_gate_runs_on_extraction_changes_weekly_and_within_its_budget() -> None:
    workflow = load("extraction-gate.yml")
    on = triggers(workflow)
    paths = set(on["pull_request"]["paths"])
    assert {
        "es/extract/**",
        "es/sources/ccnews/extraction.py",
        "es/sources/ccnews/configs.json",
        "uv.lock",
        "ops/ci/extraction_gate/**",
        "eval/results/extraction-gate/**",
    } <= paths
    assert len(on["schedule"]) == 1 and on["schedule"][0]["cron"].endswith("* * 1")  # weekly
    job = workflow["jobs"]["extraction-gate"]
    assert job["name"] == "extraction-gate" and job["timeout-minutes"] <= 8  # the gate itself: <= 4 min
    runs = [s.get("run", "") for s in job["steps"]]
    fetch = next(i for i, r in enumerate(runs) if "fetch_benchmark.sh" in r)
    gate = next(i for i, r in enumerate(runs) if "tests/network/extraction_gate" in r)
    assert fetch < gate  # fetched at setup, then run offline
    assert "-m network" in runs[gate]


# ---- nightly.yml ---------------------------------------------------------------------------------------------------


def test_nightly_is_scheduled_and_carries_the_minutes_report() -> None:
    workflow = load("nightly.yml")
    assert triggers(workflow)["schedule"]
    report = next(s for s in steps(workflow, "minutes") if s.get("id") == "report")
    assert "ops/ci/minutes.py" in report["run"]
    assert "--work-job nightly" in report["run"]
    assert report["env"]["GITHUB_TOKEN"] == "${{ github.token }}"  # noqa: S105 - the workflow's own read token
    assert workflow["permissions"] == {"contents": "read", "actions": "read"}
    work = workflow["jobs"]["nightly"]
    assert work["needs"] == "minutes"
    assert work["if"] == "needs.minutes.outputs.run == 'true'"
    assert work.get("name", "nightly") == "nightly"  # the job minutes.py looks for


def test_nightly_runs_its_locator_tests_against_the_test_database_with_a_configured_contact() -> None:
    """M1.4: the known-item test (REQ-C2-04) needs the Postgres layer and the archive's contact URL, which is a
    repository variable, never a literal in the workflow (Part 04 §4.3)."""
    work = steps(load("nightly.yml"), "nightly")
    names = [s.get("name") for s in work]
    assert names.index("Test database") < names.index("Network tests of nightly")
    assert next(s for s in work if s.get("name") == "Test database")["run"].strip() == "make testdb"
    network = next(s for s in work if s.get("name") == "Network tests of nightly")
    assert network["env"]["ES_CCNEWS_CONTACT_URL"] == "${{ vars.ES_CCNEWS_CONTACT_URL }}"
    assert network["env"]["ES_TEST_DSN"].startswith("postgresql://es_owner@127.0.0.1:")
    assert "pytest -m network tests/network/nightly" in network["run"]


# ---- eval-replay.yml (M1.10; Part 10 §10.12) -------------------------------------------------------------------


def _replay_steps() -> list[dict[str, Any]]:
    return steps(load("eval-replay.yml"), "eval-replay")


def test_eval_replay_runs_on_section_11_6_paths_and_nightly_under_the_minutes_throttle() -> None:
    workflow = load("eval-replay.yml")
    on = triggers(workflow)
    paths = set(on["pull_request"]["paths"])
    assert {"es/search/**", "es/llm/**", "es/ingest/**", "es/db/migrations/**", "eval/**"} <= paths
    # What else moves the replayed ranking (ADR-039): the settings, the source, the read predicates, the fake.
    assert {"config/search.toml", "es/config/**", "es/sources/**", "es/db/**", "tests/fakes/voyage.py"} <= paths
    assert on["schedule"] and "workflow_dispatch" in on
    report = next(s for s in steps(workflow, "minutes") if s.get("id") == "report")
    assert "ops/ci/minutes.py" in report["run"] and "--work-job eval-replay" in report["run"]
    assert "--workflow eval-replay.yml" in report["run"]
    assert workflow["jobs"]["minutes"]["if"] == "github.event_name != 'pull_request'"
    work = workflow["jobs"]["eval-replay"]
    assert work["name"] == "eval-replay" and work["needs"] == "minutes"  # the job minutes.py looks for
    assert "needs.minutes.outputs.run == 'true'" in work["if"] and "github.event_name == 'pull_request'" in work["if"]


MEASURE_STEP = "Replay, egress blocked"
COMPLETE = "(steps.status.outputs.complete == 'true' || steps.after.outputs.complete == 'true')"


def _by_name(work: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {s["name"]: s for s in work if "name" in s}


def _flat(condition: str) -> str:
    return " ".join(str(condition).split())


def test_eval_replay_materialization_is_the_only_network_step_and_reaches_the_archive_only() -> None:
    """REQ-D3-22 (M1.10a, ADR-040): one step holds the archive's contact URL and runs `es-eval replay materialize`,
    only when the job materializes, under its own 15-minute limit; no step selects the `network` tests."""
    work = _replay_steps()
    marks = ("-m network", "replay materialize", "eval-replay-materialize", "tests/network")
    network = [
        s for s in work if any(m in s.get("run", "") for m in marks) or "ES_CCNEWS_CONTACT_URL" in str(s.get("env"))
    ]
    assert len(network) == 1
    step = network[0]
    assert step["name"] == "Materialize the slice (network)"
    assert step["run"].strip() == "PYTHONPATH=.:eval uv run --no-sync python -m es_eval replay materialize"
    assert step["env"] == {"ES_CCNEWS_CONTACT_URL": "${{ vars.ES_CCNEWS_CONTACT_URL }}"}
    assert step["if"] == "steps.decide.outputs.action == 'materialize'"
    assert step["timeout-minutes"] == 15
    from es_eval import replay

    # The in-step deadline leaves the slowest request (connect, then response and body reads) inside the hard stop.
    from es.sources.ccnews.client import CcNewsClient

    assert step["timeout-minutes"] * 60 == replay.MATERIALIZE_LIMIT_S
    with CcNewsClient.fixture("http://127.0.0.1:9") as client:  # the client's own timeouts (no request is made)
        timeout = client.http.timeout
    assert timeout.connect is not None and timeout.write is not None and timeout.read is not None
    # 30 s to connect, 30 s to write, then the response and two body reads at up to 60 s each.
    slowest = timeout.connect + timeout.write + 3 * timeout.read
    assert replay.MATERIALIZE_DEADLINE_S + slowest + 60 <= replay.MATERIALIZE_LIMIT_S  # 60 s: the process's start
    assert not any(str(s.get("uses", "")).startswith("actions/cache@") for s in work)  # its post step would save
    # The copy cache's base (es.ops.copy_cache.default_cache_dir) is set through GITHUB_ENV before the cache steps: a
    # job-level `env` cannot read the `runner` context, and the path is never a home path in the repository.
    names = [s.get("name") for s in work]
    where = next(s for s in work if s.get("name") == "Copy cache location")
    assert where["run"].strip() == 'echo "XDG_CACHE_HOME=$RUNNER_TEMP/xdg-cache" >> "$GITHUB_ENV"'
    assert names.index("Copy cache location") < names.index("Restore the materialized slice")
    assert "env" not in load("eval-replay.yml")["jobs"]["eval-replay"]
    path = "${{ runner.temp }}/xdg-cache/episteme-search/eval-replay"
    cache_steps = [
        s for s in work if str(s.get("uses", "")).startswith(("actions/cache/save@", "actions/cache/restore@"))
    ]
    assert len(cache_steps) == 3 and all(s["with"]["path"] == path for s in cache_steps)
    # The archive host is the client's pin (Part 04 §4.3), not a workflow literal.
    from es.sources.ccnews.client import CCNEWS_HOST

    assert CCNEWS_HOST == "data.commoncrawl.org"


def test_eval_replay_restores_the_month_key_then_its_newest_partial_and_decides_on_an_exact_hit() -> None:
    """ADR-040: `key` is the month key and `restore-keys` its partial prefix (month key + PARTIAL_SEPARATOR), so a
    partial copy of another month, manifest or extractor is never restored; `decide` reads `cache-hit` (an exact
    match) and the status step's `complete`, never `cache-matched-key`."""
    from es_eval import replay

    work = _replay_steps()
    by = _by_name(work)
    restore = by["Restore the materialized slice"]
    assert restore["uses"].startswith("actions/cache/restore@") and restore["id"] == "restore"
    assert restore["with"]["key"] == "${{ steps.key.outputs.key }}"
    assert restore["with"]["restore-keys"] == "${{ steps.key.outputs.key }}" + replay.PARTIAL_SEPARATOR
    assert replay.PARTIAL_SEPARATOR == "-partial-"
    status = by["Slice status"]
    assert status["id"] == "status" and "es_eval replay status" in status["run"]
    assert '--github-output "$GITHUB_OUTPUT"' in status["run"] and "--since" not in status["run"]
    decide = by["Decide"]
    assert decide["env"] == {"CACHE_HIT": "${{ steps.restore.outputs.cache-hit }}",
                             "COMPLETE": "${{ steps.status.outputs.complete }}"}  # fmt: skip
    assert "replay decide" in decide["run"] and '--complete "$COMPLETE"' in decide["run"]
    assert '--github-output "$GITHUB_OUTPUT"' in decide["run"]  # evaluation code reads no variable itself
    assert "cache-matched-key" not in (WORKFLOWS / "eval-replay.yml").read_text(encoding="utf-8")
    names = [s.get("name") for s in work]
    assert names.index("Restore the materialized slice") < names.index("Slice status") < names.index("Decide")
    assert names.index("Decide") < names.index("Materialize the slice (network)")


def test_eval_replay_saves_only_on_main_a_run_unique_partial_after_any_fetch_and_the_month_key_when_complete() -> None:
    """ADR-040: every save is gated on `main`; the partial save runs after a failed or timed-out fetch (`always()`),
    only when the copy grew (a string output) and is incomplete, under a key unique to the run; the month-key save
    needs a complete, verified slice and no exact hit."""
    by = _by_name(_replay_steps())
    saves = [s for s in _replay_steps() if str(s.get("uses", "")).startswith("actions/cache/save@")]
    assert len(saves) == 2
    for save in saves:
        assert "github.ref == 'refs/heads/main'" in _flat(save["if"])
    after = by["Slice status after the fetch"]
    assert after["id"] == "after" and _flat(after["if"]).startswith("always() && ")
    assert "steps.decide.outputs.action == 'materialize'" in after["if"]
    assert '--since "$RESTORED"' in after["run"] and after["env"] == {"RESTORED": "${{ steps.status.outputs.have }}"}
    assert "--summary" in after["run"] and "--annotate" in after["run"]
    partial = by["Save the partial slice (main only)"]
    cond = _flat(partial["if"])
    assert cond.startswith("always() && ")
    assert "steps.after.outputs.grew == 'true'" in cond and "steps.after.outputs.complete == 'false'" in cond
    assert (
        partial["with"]["key"] == "${{ steps.key.outputs.key }}-partial-${{ github.run_id }}-${{ github.run_attempt }}"
    )
    month = by["Save the materialized slice (main only)"]
    cond = _flat(month["if"])
    assert month["with"]["key"] == "${{ steps.key.outputs.key }}"
    assert "steps.restore.outputs.cache-hit != 'true'" in cond and COMPLETE in cond
    names = [s.get("name") for s in _replay_steps()]
    order = ["Materialize the slice (network)", "Slice status after the fetch", "Save the partial slice (main only)",
             "Save the materialized slice (main only)", "Test database", MEASURE_STEP]  # fmt: skip
    assert [n for n in names if n in order] == order


def test_eval_replay_measures_with_egress_blocked_only_a_complete_slice_and_skips_a_cold_pull_request() -> None:
    work = _replay_steps()
    by = _by_name(work)
    measure = by[MEASURE_STEP]
    assert measure["run"].strip() == "make eval-replay-measure" and "env" not in measure
    assert _flat(measure["if"]) == f"steps.decide.outputs.action != 'cold' && {COMPLETE}"
    assert _flat(by["Test database"]["if"]) == _flat(measure["if"])  # materialize-only runs start no database
    assert by["Test database"]["run"].strip() == "make testdb"
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = makefile.split("\neval-replay-measure:", 1)[1].split("\n\n", 1)[0]
    assert "es_eval replay run" in recipe  # `replay run` installs the process-wide socket guard first
    assert '$(if $(GITHUB_STEP_SUMMARY),--annotate --summary "$(GITHUB_STEP_SUMMARY)")' in recipe
    cold = by["Not run, cold cache"]
    assert cold["if"] == "steps.decide.outputs.action == 'cold'" and "not run, cold cache" in cold["run"]


def test_eval_replay_never_cancels_on_main_and_its_throttle_counts_only_a_measured_run() -> None:
    """ADR-040: the minutes job passes the measure step's exact name as `--work-step`, so a materializing run does not
    count as completed; concurrency cancels pull requests only."""
    workflow = load("eval-replay.yml")
    assert workflow["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    report = next(s for s in steps(workflow, "minutes") if s.get("id") == "report")
    assert f'--work-step "{MEASURE_STEP}"' in report["run"]
    assert MEASURE_STEP in _by_name(_replay_steps())
    nightly = next(s for s in steps(load("nightly.yml"), "minutes") if s.get("id") == "report")
    assert "--work-step" not in nightly["run"]  # nightly's throttle is unchanged


def test_worksheet_check_is_a_test_step() -> None:
    """REQ-D2-01: CI runs worksheet.py --check (through `make worksheet-check`)."""
    targets = make_targets((REPO_ROOT / "Makefile").read_text(encoding="utf-8"))
    assert "worksheet-check" in expand(targets, "test")
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "docs/design/capacity/worksheet.py --check" in makefile
    assert any(s.get("run", "").strip() == "make worksheet-check" for s in steps(load("ci.yml"), "test"))


def test_workflow_paths_exist() -> None:
    for script in ("ops/ci/docs_only.py", "ops/ci/minutes.py"):
        assert Path(REPO_ROOT, script).is_file()
