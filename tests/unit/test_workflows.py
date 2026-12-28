"""The CI workflow set (spec §11.6; REQ-E1-09, REQ-E1-10, REQ-D2-01, REQ-D3-21, REQ-D3-22; I-8): ci, images, nightly,
eval-replay, and from M4c.4b deploy (Part 09 §9.9; REQ-D1-18, REQ-D1-19, REQ-E1-20)."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.support.infra import recorded
from tests.support.loader import load_script
from tests.support.pins import REPO_ROOT

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
WORKFLOW_FILES = sorted(p.name for p in WORKFLOWS.iterdir() if p.suffix in (".yml", ".yaml"))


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
    assert {"ci.yml", "deploy.yml", "eval-replay.yml", "images.yml", "nightly.yml"} <= set(WORKFLOW_FILES)


@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_every_workflow_runs_on_ubuntu_24_04_and_cancels_superseded_runs(name: str) -> None:
    workflow = load(name)
    for job_id, job in workflow["jobs"].items():
        assert job["runs-on"] == "ubuntu-24.04", (name, job_id)
        assert job.get("timeout-minutes"), (name, job_id)
    concurrency = workflow["concurrency"]
    assert "github.ref" in concurrency["group"]
    if name in ("eval-replay.yml", "images.yml"):  # never cancelled on `main` (ADR-040; ADR-077: every merge's
        # images run completes, so deploy.yml finds one); pull requests cancel, as everywhere
        assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    elif name == "deploy.yml":  # one run at a time, and nothing cancels a running deploy (§9.9)
        assert concurrency["cancel-in-progress"] is False
    else:
        assert concurrency["cancel-in-progress"] is True


FEDERATED = {"images.yml": ("images", "ci"), "deploy.yml": ("deploy", "deployer")}  # workflow: (job, account)
REFUSAL_ONLY = {"live-checks.yml": "federation"}  # workflow: the job whose token Google must refuse (REQ-D1-17)


def federated_account_id(account: str) -> str:
    """The id of the account ``ops/infra`` lets pool ``es-github-<account>`` impersonate, read from the program under
    its mocks: a role's name is not its id (``es-ci@`` is ``es-ci-sa``, §9.1, Q-108; M4c.9a)."""
    (member,) = [
        r for r in recorded().of("gcp:serviceaccount/iAMMember:IAMMember")
        if r.inputs["role"] == "roles/iam.workloadIdentityUser"
        and f"/workloadIdentityPools/es-github-{account}/" in r.inputs["member"]
    ]  # fmt: skip
    return str(member.inputs["serviceAccountId"]).rsplit("/", 1)[-1].split("@")[0]


AUTH = "google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77"


@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_no_workflow_holds_a_long_lived_credential_and_only_two_federate(name: str) -> None:
    """REQ-E1-20 re-checked (I-8): no secret and no key anywhere; `test` (ci.yml) holds none; images.yml and deploy.yml
    hold one federated login each, through the pinned action, by provider and service account only."""
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    assert "secrets." not in text
    assert not re.search(r"GOOGLE_APPLICATION_CREDENTIALS|credentials_json|aws-actions|azure/login|gcloud auth", text)
    assert not re.search(r"(?i)(api[_-]?key|password)\s*:", text)
    permissions = load(name)["permissions"]
    assert all(level == "read" for level in permissions.values()), permissions
    logins = [
        (job_id, step) for job_id, job in load(name)["jobs"].items() for step in job["steps"]
        if "google-github-actions/auth" in step.get("uses", "")
    ]  # fmt: skip
    if name in REFUSAL_ONLY:  # holds GitHub's OIDC token to show that Google refuses it (ADR-086)
        assert not logins and "google-github-actions/auth" not in text, name
        job_id = REFUSAL_ONLY[name]
        for other, job in load(name)["jobs"].items():
            assert ("id-token" in job.get("permissions", {})) == (other == job_id), (name, other)
        assert load(name)["jobs"][job_id]["permissions"] == {"contents": "read", "id-token": "write"}
        runs = [s["run"] for s in load(name)["jobs"][job_id]["steps"] if "run" in s]
        assert runs and all(r.startswith("python3 ops/ci/federation_check.py ") for r in runs), runs
        return
    if name not in FEDERATED:
        assert not logins and "id-token" not in text and "google-github-actions/auth" not in text, name
        return
    job, account = FEDERATED[name]
    ((login_job, login),) = logins
    assert login_job == job and login["uses"] == AUTH
    assert set(login["with"]) <= {"workload_identity_provider", "service_account", "token_format",
                                  "create_credentials_file", "export_environment_variables"}  # fmt: skip
    assert login["with"]["workload_identity_provider"] == (
        "projects/${{ vars.ES_GCP_PROJECT_NUMBER }}/locations/global/workloadIdentityPools/"
        f"es-github-{account}/providers/github"
    )  # the pool ops/infra/es_infra/iam.py federates for that account alone
    sa = f"{federated_account_id(account)}@${{{{ vars.ES_GCP_PROJECT }}}}.iam.gserviceaccount.com"
    assert login["with"]["service_account"] == sa
    assert load(name)["jobs"][job]["permissions"]["id-token"] == "write"
    assert "ci.yml" not in FEDERATED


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
    "sync", "lock-check", "ruff", "mypy", "lint-harness", "migrations", "worksheet-check", "docs", "testdb", "pytest",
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


def test_the_test_job_s_frame() -> None:
    """One job, stopped at 15 minutes, the public-safety lint before the docs-only classification, and the step name
    ``ops/ci/ci_median.py`` finds its sample by (§11.6; REQ-E1-09; M3.4c AC-8)."""
    jobs = load("ci.yml")["jobs"]
    assert list(jobs) == ["test"] and jobs["test"]["timeout-minutes"] == 15
    runs = [s.get("run", "") for s in jobs["test"]["steps"] if "run" in s]
    assert runs[0] == "python3 tests/lint/public.py" and "ops/ci/docs_only.py" in runs[1]
    (pytest_step,) = [s for s in jobs["test"]["steps"] if s.get("run") == "make pytest"]
    assert pytest_step["name"] == load_script("ops/ci/ci_median.py").WORK_STEP


def test_the_mypy_cache_is_keyed_by_every_input_and_skipped_with_the_work() -> None:
    """M4c.2a (ADR-073): the combined cache action, pinned; its key holds the lock, the configuration and the Python and
    mypy versions; its condition is the docs-only one, so it saves on every branch, and it holds nothing but mypy's
    data."""
    job = steps(load("ci.yml"), "test")
    by_name = {s.get("name"): s for s in job}
    key_step, cache, mypy = by_name["mypy cache key"], by_name["mypy cache"], by_name["mypy"]
    assert job.index(key_step) < job.index(cache) < job.index(mypy)
    assert cache["uses"].startswith("actions/cache@") and cache["with"]["path"] == ".mypy_cache"
    assert set(cache["with"]) == {"path", "key", "restore-keys"}
    key, restore = cache["with"]["key"], cache["with"]["restore-keys"].strip()
    inputs = (
        "mypy-${{ runner.os }}-${{ steps.mypy-key.outputs.versions }}-${{ hashFiles('uv.lock', 'pyproject.toml') }}-"
    )
    # The week refreshes the cache as the tree moves; a new week restores the last one of the same inputs only.
    assert key == inputs + "${{ steps.mypy-key.outputs.week }}" and restore == inputs
    assert "platform.python_version()" in key_step["run"] and "mypy.version.__version__" in key_step["run"]
    assert "date -u +%G-W%V" in key_step["run"]
    for step in (key_step, cache):
        assert step["if"] == "steps.scope.outputs.docs_only != 'true'"


# ---- images.yml ----------------------------------------------------------------------------------------------------


def test_images_is_path_filtered_as_section_11_6_says() -> None:
    paths = set(triggers(load("images.yml"))["pull_request"]["paths"])
    assert {"Dockerfile", "docker/**", "uv.lock", "compose.yaml", "compose.prod.yaml", "ops/**"} <= paths
    assert triggers(load("images.yml"))["push"] == {"branches": ["main"]}  # every merge to main, unfiltered (M4c.4)


def test_images_builds_both_and_runs_the_image_tests() -> None:
    runs = "\n".join(s.get("run", "") for s in steps(load("images.yml"), "images"))
    assert "docker build" in runs and "--tag es-app:ci ." in runs
    assert "--file docker/db/Dockerfile" in runs
    assert "pytest -m image tests/images" in runs
    assert "docker push" not in runs  # pushes happen in ops/ci/release.py, on main only


def test_images_migrates_and_runs_the_schema_tests_on_the_built_db() -> None:
    """§11.4.2 (O1): `images` migrates and runs the schema tests on the built db before it is pushed (M0.2)."""
    job = steps(load("images.yml"), "images")
    names = [s.get("name", "") for s in job]
    migrate = next(s for s in job if "migrate_and_gate" in s.get("run", ""))
    assert "es-app:ci python -m es.ops.migrate_and_gate" in " ".join(migrate["run"].split())
    assert "ES_DATABASE_URL=postgresql://es_owner@127.0.0.1:5432/es" in migrate["run"]
    # Found by its name (M4c.2a): what its pytest commands collect is the selection check's (check_images).
    schema = next(s for s in job if s.get("name") == "Migrate and schema tests on the built db")
    commands = [line.split() for line in schema["run"].replace("\\\n", " ").splitlines() if "pytest" in line.split()]
    assert any(c[c.index("pytest") + 1] == "tests/db" for c in commands), commands
    paths = [word for c in commands for word in c[c.index("pytest") + 1 :] if "/" in word and word[0] != "-"]
    assert paths and all(path.startswith("tests/db") for path in paths), paths
    assert schema["env"]["ES_TEST_DSN"] == "postgresql://es_owner@127.0.0.1:5432/es"  # the server Start db started
    assert "--publish 127.0.0.1:5432:5432" in next(s for s in job if s.get("name") == "Start db")["run"]
    start = next(s for s in job if s.get("name") == "Start db")
    assert "POSTGRES_USER=es_owner" in start["run"] and "es-db:ci" in start["run"]
    assert names.index("Start db") < job.index(migrate) < job.index(schema)


def test_the_images_job_s_frame() -> None:
    """One job named `images`, stopped at 15 minutes; the db step after the image tests and the migrate step; the server
    `Start db` starts is the built image on its own configuration (§11.4.2, O1; §11.6; M4c.2a AC-9). The rest of the
    file is held by the ticket's diff, so that M4c.4b's push steps need no change here."""
    jobs = load("images.yml")["jobs"]
    assert list(jobs) == ["images"] and jobs["images"]["name"] == "images"
    assert jobs["images"]["timeout-minutes"] == 15
    job = jobs["images"]["steps"]
    names = [s.get("name", "") for s in job]
    migrate = next(n for n, s in enumerate(job) if "migrate_and_gate" in s.get("run", ""))
    db = names.index("Migrate and schema tests on the built db")
    assert names.index("Image tests") < db and migrate < db
    # The whole `docker run` command, its continuations joined: the image's own CMD, so no `postgres` and no `-c`.
    command = job[names.index("Start db")]["run"].replace("\\\n", " ").splitlines()[0]
    words = command.split()
    assert words[:2] == ["docker", "run"] and words[-1] == "es-db:ci", words
    assert "-c" not in words and "postgres" not in words


def test_images_wires_caddy_validate_and_nft_check() -> None:
    by_name = {s.get("name"): s for s in steps(load("images.yml"), "images")}
    assert "caddy validate" in by_name["caddy validate"]["run"]
    assert "hashFiles('ops/Caddyfile')" in by_name["caddy validate"]["if"]
    assert "nft --check" in by_name["nft -c"]["run"]
    assert "check_script()" in by_name["nft -c"]["run"] and "nft --check --file -" in by_name["nft -c"]["run"]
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


def test_nightly_runs_the_edge_compose_test_weekly_under_the_minutes_throttle() -> None:
    """REQ-F1-15 (§11.6: "once a week the `tls internal` Compose test"): Monday's run or a dispatch, journald."""
    job = load("nightly.yml")["jobs"]["edge"]
    assert job["needs"] == "minutes" and job["if"] == "needs.minutes.outputs.run == 'true'"
    first, *rest = job["steps"]
    assert first["id"] == "weekly" and "date -u +%u" in first["run"] and "workflow_dispatch" in first["run"]
    assert all(step["if"] == "steps.weekly.outputs.run == 'true'" for step in rest)
    test = next(step for step in rest if step.get("name") == "Edge Compose test")
    assert test["run"] == "uv run --no-sync pytest -m compose tests/images/test_edge_compose.py"
    assert "ES_COMPOSE_LOG_DRIVER" not in str(job)  # the journald driver, as on the VM


def test_nightly_runs_the_es_deploy_compose_test_under_the_minutes_throttle() -> None:
    """REQ-D1-19 (M4c.4b): the `deploy` job builds both images from the tree and runs the es-deploy Compose test."""
    job = load("nightly.yml")["jobs"]["deploy"]
    assert job["needs"] == "minutes" and job["if"] == "needs.minutes.outputs.run == 'true'"
    runs = [s.get("run", "") for s in job["steps"]]
    assert any("--tag es-app:ci" in r and "--tag es-db:ci" in r for r in runs)
    (test,) = [s for s in job["steps"] if "pytest" in s.get("run", "")]
    assert test["run"] == "uv run --no-sync pytest -m compose tests/images/test_deploy_compose.py"
    assert test["env"] == {"ES_APP_IMAGE": "es-app:ci", "ES_DB_IMAGE": "es-db:ci"}
    assert (REPO_ROOT / "tests/images/test_deploy_compose.py").is_file()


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
    assert len(cache_steps) == 4 and all(s["with"]["path"] == path for s in cache_steps)  # two restores, two saves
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
    # ADR-042 narrows this pin: `cache-matched-key` is read only by the seed restore's condition and the prune step.
    assert "cache-matched-key" not in str(decide) and "cache-matched-key" not in str(by["Save decision"])
    names = [s.get("name") for s in work]
    assert names.index("Restore the materialized slice") < names.index("Slice status") < names.index("Decide")
    assert names.index("Decide") < names.index("Materialize the slice (network)")


def test_eval_replay_saves_only_on_main_a_run_unique_partial_after_any_fetch_and_the_month_key_when_complete() -> None:
    """ADR-040, as ADR-042 computes it: every save is gated on `main` and runs after a failed or timed-out fetch
    (`always()`); the partial save under a key unique to the run, the month-key save under the month key; which one
    (if any) is the `Save decision` step's `save` (unit-tested in `replay.save_decision`)."""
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
    assert _flat(partial["if"]) == "always() && steps.save.outputs.save == 'partial' && github.ref == 'refs/heads/main'"
    assert (
        partial["with"]["key"] == "${{ steps.key.outputs.key }}-partial-${{ github.run_id }}-${{ github.run_attempt }}"
    )
    month = by["Save the materialized slice (main only)"]
    assert _flat(month["if"]) == "always() && steps.save.outputs.save == 'month' && github.ref == 'refs/heads/main'"
    assert month["with"]["key"] == "${{ steps.key.outputs.key }}"
    names = [s.get("name") for s in _replay_steps()]
    order = ["Materialize the slice (network)", "Slice status after the fetch", "Save decision",
             "Save the partial slice (main only)", "Save the materialized slice (main only)", "Test database",
             MEASURE_STEP]  # fmt: skip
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


# ---- eval-replay.yml: the month seed and the deletion job (M1.10b, ADR-042) ------------------------------------------

SEED_STEP = "Restore last month's copy as a seed (main only)"
PRUNE_STEP = "Prune the copy (main only)"
CLEANUP = "cache-cleanup"
CLEANUP_IF = "${{ !cancelled() && github.event_name != 'pull_request' && github.ref == 'refs/heads/main' }}"
CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"


def test_eval_replay_seeds_a_new_month_only_on_main_inside_the_window_after_a_current_month_miss() -> None:
    """AC-5: the seed restore is a separate restore of `seed_key` (exact, then its newest partial), on `main` only,
    inside the window, when the current-month restore matched nothing; the prune runs after both restores and before
    the status, and is the only other reader of `cache-matched-key`; `decide` reads the current-month `cache-hit`."""
    from es_eval import replay

    work = _replay_steps()
    by = _by_name(work)
    names = [s.get("name") for s in work]
    key = by["Cache key"]
    assert key["id"] == "key"
    assert key["run"].strip() == (
        'PYTHONPATH=.:eval uv run --no-sync python -m es_eval replay key --github-output "$GITHUB_OUTPUT"'
    )
    assert "echo" not in key["run"]  # the command writes every output itself, `key` once
    assert load("eval-replay.yml")["jobs"]["eval-replay"]["outputs"] == {"key": "${{ steps.key.outputs.key }}"}
    seed = by[SEED_STEP]
    assert seed["id"] == "seed" and seed["uses"].startswith("actions/cache/restore@")
    assert seed["with"]["key"] == "${{ steps.key.outputs.seed_key }}"
    assert seed["with"]["restore-keys"] == "${{ steps.key.outputs.seed_key }}" + replay.PARTIAL_SEPARATOR
    assert _flat(seed["if"]) == (
        "github.event_name != 'pull_request' && github.ref == 'refs/heads/main' "
        "&& steps.key.outputs.seed_allowed == 'true' && steps.restore.outputs.cache-matched-key == ''"
    )
    prune = by[PRUNE_STEP]
    assert prune["id"] == "prune"
    assert _flat(prune["if"]) == "github.event_name != 'pull_request' && github.ref == 'refs/heads/main'"
    assert prune["env"] == {"HORIZON": "${{ steps.key.outputs.horizon }}",
                            "CURRENT_MATCHED": "${{ steps.restore.outputs.cache-matched-key }}",
                            "SEED_MATCHED": "${{ steps.seed.outputs.cache-matched-key }}"}  # fmt: skip
    assert "es_eval replay prune" in prune["run"] and '--github-output "$GITHUB_OUTPUT"' in prune["run"]
    assert "${{" not in prune["run"]  # the matched keys and the horizon arrive through `env` only
    order = ["Cache key", "Restore the materialized slice", SEED_STEP, PRUNE_STEP, "Slice status", "Decide"]
    assert [n for n in names if n in order] == order
    readers = [s.get("name") for s in work if "cache-matched-key" in str(s)]
    assert readers == [SEED_STEP, PRUNE_STEP]
    assert by["Decide"]["env"]["CACHE_HIT"] == "${{ steps.restore.outputs.cache-hit }}"
    assert "steps.seed" not in str(by["Decide"]) and "steps.seed" not in str(by["Save decision"])
    assert "seed_key" not in str([s for s in work if str(s.get("uses", "")).startswith("actions/cache/save@")])
    for step in work:
        if str(step.get("uses", "")).startswith("actions/cache/save@"):
            assert step["with"]["key"].startswith("${{ steps.key.outputs.key }}"), step
    save = by["Save decision"]
    assert save["id"] == "save" and _flat(save["if"]).startswith("always() && ")
    assert "es_eval replay save-decision" in save["run"] and '--github-output "$GITHUB_OUTPUT"' in save["run"]
    assert save["env"]["CACHE_HIT"] == "${{ steps.restore.outputs.cache-hit }}"
    assert save["env"]["SEEDED"] == "${{ steps.prune.outputs.seeded }}"
    for job_id, job in load("eval-replay.yml")["jobs"].items():  # only the eval-replay job touches the Actions cache
        if job_id != "eval-replay":
            assert not any("actions/cache" in str(s.get("uses", "")) for s in job["steps"]), job_id


def _job_permissions(workflow: dict[str, Any]) -> dict[str, Any]:
    return {job_id: job.get("permissions") for job_id, job in workflow["jobs"].items()}


@pytest.mark.parametrize("name", WORKFLOW_FILES)
def test_only_the_cache_cleanup_job_holds_a_write_permission(name: str) -> None:
    """AC-10 (I-8): every workflow's own permissions are read-only maps; no job widens them, except `cache-cleanup`
    of eval-replay.yml, which holds exactly `actions: write` and `contents: read`; no trigger hands a pull request's
    code a write token or another workflow's context."""
    workflow = load(name)
    top = workflow["permissions"]
    assert isinstance(top, dict) and all(level == "read" for level in top.values()), top
    if name == "eval-replay.yml":
        assert top == {"contents": "read", "actions": "read"}
    on = triggers(workflow)
    assert not {"pull_request_target", "workflow_run", "workflow_call"} & set(on), name
    for job_id, permissions in _job_permissions(workflow).items():
        if permissions is None:
            continue
        if (name, job_id) == ("eval-replay.yml", CLEANUP):
            assert permissions == {"actions": "write", "contents": "read"}
            continue
        if job_id in (FEDERATED.get(name, ("",))[0], REFUSAL_ONLY.get(name)):  # the OIDC token federation exchanges
            # (M4c.4b), or the one Google must refuse (ADR-086), and the reads
            assert permissions == {**top, "id-token": "write"}, (name, job_id, permissions)
            continue
        assert isinstance(permissions, dict), (name, job_id, permissions)  # never `write-all` or `read-all`
        for scope, level in permissions.items():
            assert level in ("read", "none") and (level == "none" or top.get(scope) == "read"), (name, job_id, scope)
    writers = [
        (name, j) for j, p in _job_permissions(workflow).items()
        if isinstance(p, dict) and any(level == "write" for scope, level in p.items() if scope != "id-token")
    ]  # fmt: skip
    assert writers == ([("eval-replay.yml", CLEANUP)] if name == "eval-replay.yml" else [])


def test_the_cache_cleanup_job_runs_only_on_main_installs_nothing_and_reads_its_key_through_env() -> None:
    """AC-10: one exact condition (no pull request reaches the job), after `eval-replay`; the pinned checkout without
    credentials; one `run` of the standard-library module on the runner's Python; the untrusted key only in `env`;
    no secret and no variable."""
    workflow = load("eval-replay.yml")
    job = workflow["jobs"][CLEANUP]
    assert job["if"] == CLEANUP_IF
    assert job["needs"] == ["minutes", "eval-replay"] and job["timeout-minutes"] <= 5
    text = yaml.safe_dump(job)
    assert "secrets." not in text and "vars." not in text
    uses = [s for s in job["steps"] if "uses" in s]
    assert len(uses) == 1 and uses[0]["uses"] == CHECKOUT and uses[0]["with"] == {"persist-credentials": False}
    runs = [s for s in job["steps"] if "run" in s]
    assert len(runs) == 1 and len(job["steps"]) == 2
    step = runs[0]
    assert step["run"].strip() == 'python3 ops/ci/eval_replay_cache.py --repo "$GITHUB_REPOSITORY"'
    assert "${{" not in step["run"]
    assert not re.search(r"\b(uv|pip|make)\b", step["run"])
    assert step["env"] == {"GITHUB_TOKEN": "${{ github.token }}",
                           "EVAL_REPLAY_KEY": "${{ needs.eval-replay.outputs.key }}"}  # fmt: skip
    raw = (WORKFLOWS / "eval-replay.yml").read_text(encoding="utf-8")
    assert raw.count("needs.eval-replay.outputs.key") == 1  # only in that `env`
    code = [line for line in raw.splitlines() if not line.lstrip().startswith("#")]
    assert sum(line.strip() == "actions: write" for line in code) == 1  # the job's own, nowhere else
    assert Path(REPO_ROOT, "ops/ci/eval_replay_cache.py").is_file()


def test_worksheet_check_is_a_test_step() -> None:
    """REQ-D2-01: CI runs worksheet.py --check (through `make worksheet-check`)."""
    targets = make_targets((REPO_ROOT / "Makefile").read_text(encoding="utf-8"))
    assert "worksheet-check" in expand(targets, "test")
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "docs/design/capacity/worksheet.py --check" in makefile
    assert any(s.get("run", "").strip() == "make worksheet-check" for s in steps(load("ci.yml"), "test"))


def test_workflow_paths_exist() -> None:
    for script in ("ops/ci/docs_only.py", "ops/ci/minutes.py", "ops/ci/release.py", "ops/ci/deploy.py"):
        assert Path(REPO_ROOT, script).is_file()


# ---- images on main and deploy.yml (Part 09 §9.9; M4c.4b; REQ-D1-18, REQ-D1-19) -------------------------------------

ON_MAIN = "github.event_name == 'push' && github.ref == 'refs/heads/main'"


def test_images_pushes_by_digest_on_main_only_after_every_test_and_keeps_release_json() -> None:
    """REQ-D1-18 (the workflow clause): the push, its login and the artifact run only on a push to main, after the
    image, schema, caddy and nft checks; the token reaches release.py through `env` only; `release` keeps 90 days."""
    job = steps(load("images.yml"), "images")
    names = [s.get("name", "") for s in job]
    login, push, keep = (names.index(n) for n in (
        "Federation as es-ci@ (main only)", "Push by digest and write release.json (main only)",
        "Keep release.json (main only)",
    ))  # fmt: skip
    assert names[-3:] == [names[login], names[push], names[keep]]  # after every test step
    assert all(job[i]["if"] == ON_MAIN for i in (login, push, keep))
    assert [i for i, s in enumerate(job) if "main" in s.get("if", "")] == [login, push, keep]
    assert job[login]["with"]["token_format"] == "access_token"  # noqa: S105 - the output's kind, not a value
    assert job[login]["with"]["create_credentials_file"] is False  # nothing written to the workspace
    run = job[push]["run"]
    assert run == 'python3 ops/ci/release.py --registry "$ES_REGISTRY" --git-sha "$GITHUB_SHA" --out release.json'
    assert "${{" not in run
    assert job[push]["env"] == {"ES_ACCESS_TOKEN": "${{ steps.federation.outputs.access_token }}",
                                "ES_REGISTRY": "us-central1-docker.pkg.dev/${{ vars.ES_GCP_PROJECT }}/es"}  # fmt: skip
    assert job[keep]["uses"].startswith("actions/upload-artifact@")
    assert job[keep]["with"] == {"name": "release", "path": "release.json", "if-no-files-found": "error",
                                 "retention-days": 90}  # fmt: skip
    raw = (WORKFLOWS / "images.yml").read_text(encoding="utf-8")
    assert raw.count("steps.federation.outputs.access_token") == 1


def test_deploy_is_dispatch_only_on_main_serialized_and_runs_no_test_or_probe() -> None:
    """REQ-D1-19: workflow_dispatch only, with `action` (deploy or rollback) and `git_sha`; the job only on main; one
    run at a time; the four steps are ops/ci/deploy.py's, its inputs through `env`; no test, no probe, no build."""
    workflow = load("deploy.yml")
    on = triggers(workflow)
    assert list(on) == ["workflow_dispatch"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"action", "git_sha"}
    assert inputs["action"]["type"] == "choice" and inputs["action"]["options"] == ["deploy", "rollback"]
    assert inputs["git_sha"]["required"] is True and inputs["git_sha"]["type"] == "string"
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert workflow["permissions"] == {"contents": "read", "actions": "read"}
    assert list(workflow["jobs"]) == ["deploy"]
    job = workflow["jobs"]["deploy"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    uses = [s["uses"].split("@")[0] for s in job["steps"] if "uses" in s]
    assert uses == ["actions/checkout", "google-github-actions/auth"]
    assert job["steps"][0]["with"] == {"fetch-depth": 0, "persist-credentials": False}  # step 2's git history
    (run,) = [s for s in job["steps"] if "run" in s]
    assert (
        run["run"]
        == 'python3 ops/ci/deploy.py --action "$ES_ACTION" --git-sha "$ES_GIT_SHA" --repo "$GITHUB_REPOSITORY"'
    )
    assert run["env"]["ES_ACTION"] == "${{ inputs.action }}" and run["env"]["ES_GIT_SHA"] == "${{ inputs.git_sha }}"
    assert set(run["env"]) == {"GITHUB_TOKEN", "ES_GCP_PROJECT", "ES_GCP_ZONE", "ES_ACTION", "ES_GIT_SHA"}
    raw = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")
    code = "\n".join(line for line in raw.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"pytest|es-probe|make |docker build|uv ", code)
    assert code.count("inputs.") == 2  # only in that `env`, never interpolated into a script
