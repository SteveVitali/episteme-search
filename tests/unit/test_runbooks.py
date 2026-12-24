"""The runbooks against the spec (M4c.6 AC-1 and AC-8; spec Part 09 §9.13, §9.12; Part 10 §10.2, §10.4, §10.5; Part 06
§6.13; Part 11 §11.13; REQ-D1-31's documentation test, REQ-F1-23, REQ-E1-19, REQ-D1-30, REQ-D2-09, REQ-C4-29,
REQ-D2-11, REQ-D2-12; ADR-080).

RB-1 to RB-13 and RB-C6-1, each `# RB-<id> <title>` with Trigger, Steps and a non-empty Verify; RB-8 carries §10.2's
ladder verbatim with REQ-D2-08's metric as its trigger; RB-9 carries 12_D1 F15's record; RB-5 the cold path's budget
move and the drill marker before anything runs; RB-7 the monthly reconciliation and cost review with their records.
Every `es-admin`, `es-edge` and `python -m es.ops.…` command a runbook names exists, and no runbook holds an address,
an email address or a secret. The texts are read as the operator reads them: whitespace runs are one space.
"""

from __future__ import annotations

import argparse
import importlib
import re
from pathlib import Path

import pytest
from es_infra.base import new_ctx

from es.ops import admin
from es.ops.window_ladder import ladder_step
from tests.support.pins import REPO_ROOT

RUNBOOKS = REPO_ROOT / "ops" / "runbook"
SPEC = REPO_ROOT / "docs" / "spec_src"
OPS_LOG = REPO_ROOT / "docs" / "ops-log" / "README.md"
IDS = [*(f"RB-{n}" for n in range(1, 14)), "RB-C6-1"]
_SPAN = re.compile(r"`([^`]+)`")
_TEXT_BLOCK = re.compile(r"^ *```text\n(.*?)\n *```$", re.MULTILINE | re.DOTALL)


def path_of(rb: str) -> Path:
    number = rb.removeprefix("RB-")
    return RUNBOOKS / (f"RB-{int(number):02d}.md" if number.isdigit() else f"{rb}.md")


def text(rb: str) -> str:
    return path_of(rb).read_text(encoding="utf-8")


def flat(value: str) -> str:
    return " ".join(value.split())


def sections(rb: str) -> dict[str, str]:
    parts = re.split(r"^## (.+)$", text(rb), flags=re.MULTILINE)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def spec_rows() -> dict[str, str]:
    """§9.13's runbook table: id → title (`| **RB-1 Deploy**: a merged change | … |`)."""
    part = (SPEC / "09_edge-deployment-ops.md").read_text(encoding="utf-8")
    return dict(re.findall(r"^\| \*\*(RB-[0-9C-]+) ([^*]+?)\*\*", part, re.MULTILINE))


def spans(prefix: str) -> list[str]:
    found: list[str] = []
    for rb in IDS:
        found += [flat(s) for s in _SPAN.findall(text(rb)) if flat(s).startswith(prefix)]
    return found


# ---- AC-1: the files, the ids and the three sections (REQ-D1-31, REQ-F1-23, REQ-E1-19) ---------------------------


def test_the_runbook_directory_holds_rb_1_to_rb_13_and_rb_c6_1_and_its_readme() -> None:
    assert sorted(p.name for p in RUNBOOKS.glob("*.md")) == sorted([path_of(rb).name for rb in IDS] + ["README.md"])


def test_the_ids_and_titles_are_section_9_13s() -> None:
    rows = spec_rows()
    assert list(rows) == IDS  # the spec's table has every id, in this order
    for rb in IDS:
        first = text(rb).splitlines()[0]
        assert first == f"# {rb} {rows[rb]}", first


@pytest.mark.parametrize("rb", IDS)
def test_each_runbook_has_trigger_steps_and_verify_in_that_order(rb: str) -> None:
    found = sections(rb)
    assert list(found)[:3] == ["Trigger", "Steps", "Verify"]
    assert flat(found["Trigger"]) and flat(found["Verify"])
    assert re.search(r"^1\. ", found["Steps"], re.MULTILINE), "the steps are numbered"
    assert re.search(r"^- |\w", found["Verify"], re.MULTILINE)


# ---- what each runbook must carry ---------------------------------------------------------------------------------


def test_rb_8_carries_the_ladder_verbatim_with_req_d2_08s_metric_as_its_trigger() -> None:
    """REQ-D2-09, REQ-F3-04: §10.2's ladder text, the 4.0 GB alert and 3.5 GB ticket of the metric, the tabletop."""
    [ladder] = [b for b in _TEXT_BLOCK.findall((SPEC / "10_capacity-cost-evaluation.md").read_text(encoding="utf-8"))
                if b.startswith("1  confirm on the VM")]  # fmt: skip
    rb8 = text("RB-8")
    assert [b for b in _TEXT_BLOCK.findall(rb8) if "\n".join(line.removeprefix("   ") for line in b.splitlines())
            == ladder], "RB-8 holds §10.2's ladder"  # fmt: skip
    trigger = flat(sections("RB-8")["Trigger"])
    for needle in ("REQ-D2-08", "pg_relation_size", "`hot-set` at 4.0 GB", "`hot-set-ticket` at 3.5 GB"):
        assert needle in trigger, needle
    steps = flat(sections("RB-8")["Steps"])
    for needle in ("python -m es.ops.window_ladder", "es-admin window set", "cannot be undone",
                   "VACUUM FULL search_text"):  # fmt: skip
        assert needle in steps, needle
    verify = flat(sections("RB-8")["Verify"])
    assert "4.1 GB" in verify and "**75**" in verify
    assert ladder_step(90, 4_100_000_000, 4_000_000_000).proposed_days == 75  # the figure RB-8 states is the code's


def test_rb_8_records_the_local_rebuild_figure_and_the_missing_window_key() -> None:
    """Part 03 §3.14's open item as a local figure; D-M1.7a-4: the re-seed at 90 and the command that restores it."""
    found = sections("RB-8")
    rebuild = flat(found["The rebuild time after a shortened window (Part 03 §3.14's open item)"])
    assert "Measured locally, not on the VM" in rebuild and "VACUUM FULL search_docs" in rebuild
    assert re.search(r"\| `VACUUM FULL search_text` \(.*?\) \| \d+(\.\d+)? \|", rebuild)
    missing = flat(found["When `window_days` is missing"])
    assert "**90**" in missing and "es-admin window set <days> --reason <text>" in missing
    assert "migrate_and_gate: window: search_window() is 90 days" in missing


def test_rb_9_carries_f15s_record_as_its_rehearsal_until_the_trigger_fires() -> None:
    """REQ-D1-30: `pg_upgrade --link`, a rehearsal, a pre-upgrade snapshot and a query comparison."""
    rb9 = flat(text("RB-9"))
    for needle in ("Until §9.12's trigger fires", "12_D1 F15", "713 MB", "`--check` 1.9 s", "`--link` 5.7 s",
                   "md5 of the top-20 Hamming neighbor ids", "full-text count", "pg_upgrade --link",
                   "predeploy-pg<major>", "Rehearse on a drill VM"):  # fmt: skip
        assert needle in rb9, needle
    measured = flat((SPEC / "09_edge-deployment-ops.md").read_text(encoding="utf-8"))
    assert "`--check` 1.9 s, `--link` 5.7 s" in measured  # the record RB-9 quotes is §9.12's


def test_rb_5_moves_the_budget_before_a_real_cold_path() -> None:
    """REQ-D2-12: the re-embed cost moves from `llm_month` to `voyage_month`; `variable_month` and the cap stay."""
    rb5 = flat(text("RB-5"))
    for needle in ("Raise `voyage_month`", "lower `llm_month` by the same amount", "`variable_month` and `cap` do not "
                   "move", "$7.41", "corpus \u00d7 349 tokens a document \u00d7 $0.02 per million tokens",
                   "budget-move"):  # fmt: skip
        assert needle in rb5, needle


def test_rb_5_writes_the_drill_marker_before_the_install_the_disk_and_the_drill() -> None:
    """D-M4c.5b-1's RB-5 half (Part 09 §9.10): the marker first; the address removed before the data disk."""
    steps = flat(sections("RB-5")["Steps"])
    order = ["sudo touch /etc/es/drill", "ops/vm/install.sh /opt/es/releases", "delete-access-config",
             "attach-disk es-drill", "install.sh --mount-data", "sudo systemctl start es-stack",
             "sudo /opt/es/host/bin/es-drill"]  # fmt: skip
    at = [steps.find(s) for s in order]
    assert -1 not in at and at == sorted(at), dict(zip(order, at, strict=True))


def test_rb_1_and_rb_2_name_the_release_paths_variables_and_rb_10_answers_step_8() -> None:
    """D-M4c.4b-4: the repository variables, `deployerLogin` and `/etc/es/deployer`; a cancelled `ci` run run again;
    RB-10 is the answer to `es-deploy` step 8's `host_files`."""
    for rb in ("RB-1", "RB-2"):
        body = flat(text(rb))
        for name in ("ES_GCP_PROJECT", "ES_GCP_PROJECT_NUMBER", "ES_GCP_ZONE", "/etc/es/deployer"):
            assert f"`{name}`" in body, (rb, name)
    rb1 = flat(text("RB-1"))
    assert "`deployerLogin`" in rb1 and "cancelled" in rb1 and "run it again" in rb1 and "RB-10" in rb1
    trigger = flat(sections("RB-10")["Trigger"])
    assert "`host_files` `mismatch` or `unknown`" in trigger and "step 8" in trigger


def test_rb_1_step_1_gives_the_first_pulumi_up_in_order_before_the_variables() -> None:
    """M4c.9a (HUMAN-H18's first run, ADR-082): the backend, the empty passphrase, the stack file, the two APIs enabled
    by hand, the first `up`, the project's import through the explicit provider, then preview and `up`; and only
    then the repository variables. The release directory is the whole tree, since install.sh reads `config/`."""
    step = flat(sections("RB-1")["Steps"].split("\n2. ")[0])
    order = ["PULUMI_BACKEND_URL=gs://<state bucket>", "export PULUMI_CONFIG_PASSPHRASE=`", "Pulumi.<stack>.yaml",
             "gcloud services enable cloudbilling.googleapis.com cloudresourcemanager.googleapis.com",
             "pulumi up --stack <stack>`. The first run",
             "pulumi import gcp:organizations/project:Project es-project <project id> --protect --provider "
             "es-gcp=<provider urn>::<provider id>",
             "pulumi preview --stack <stack>", "`ES_GCP_PROJECT`", "git archive <git_sha>"]  # fmt: skip
    at = [step.find(s) for s in order]
    assert -1 not in at and at == sorted(at), dict(zip(order, at, strict=True))
    assert "`es/`, `config/` and `ops/vm/`" in step
    # The program's own note on the import is the same line (deliverable 3).
    assert "--protect --provider es-gcp=<provider urn>::<provider id>" in flat(new_ctx.__doc__ or "")


def test_rb_7_holds_the_monthly_reconciliation_and_cost_review_with_their_records() -> None:
    """REQ-C4-29: the ledger's `claude` total against the Console, drift above 10% an incident. REQ-D2-11: each billed
    line against `output.md` §8 and §9 and egress against `web_tx`; more than 20% or $2 off gets a CSV update."""
    found = sections("RB-7")
    reconciliation = flat(found["Monthly LLM reconciliation (REQ-C4-29)"])
    for needle in ("python -m es.ops.ledger_month", "`anthropic total`", "Anthropic Console",
                   "**Drift above 10% either way opens an incident** (RB-3)"):  # fmt: skip
        assert needle in reconciliation, needle
    review = flat(found["Monthly cost review (REQ-D2-11)"])
    for needle in (
        "GCP billing export",
        "Anthropic Console",
        "Voyage dashboard",
        "`output.md` §8 and §9",
        "`web_tx`",
        "**A line off by more than 20% or by more than $2 gets a CSV update**",
        "eval/ledger.jsonl",
    ):
        assert needle in review, needle
    record = flat(found["Record"])
    assert "`llm-reconciliation`: `month`, `ledger_usd`, `console_usd`, `drift_pct`, `incident`" in record
    assert "`cost-review`" in record
    assert "Monthly, on the 2nd" in flat(found["Trigger"])


def test_rb_7_says_a_restart_in_a_stopped_month_holds_only_with_the_capper_paused() -> None:
    """OPEN FINDINGS 2026-12-23 (M4c.2, ADR-072): RB-7's "start the VM" holds only until the next notification."""
    steps = flat(sections("RB-7")["Steps"])
    assert "every later notification of that month stops es-vm again" in steps and "`capper.failed`" in steps
    assert "Never automate a restart" in steps


# ---- the operations log (AC-8; ADR-080) ---------------------------------------------------------------------------


def _log_kinds() -> dict[str, str]:
    return dict(re.findall(r"^\| `([a-z-]+)` \| ([^|]+) \|", OPS_LOG.read_text(encoding="utf-8"), re.MULTILINE))


def test_every_record_a_runbook_writes_is_a_kind_of_the_operations_log() -> None:
    kinds = _log_kinds()
    for rb in IDS:
        record = sections(rb).get("Record")
        if record is None:
            continue
        named = re.findall(r"`([a-z-]+)`(?: in the operations log|:)", record)
        assert named, rb
        for kind in named:
            assert kind in kinds, (rb, kind)
    for kind in ("llm-reconciliation", "cost-review", "drill", "budget-move", "vendor-limits", "workspace-limit",
                 "dmca-designation"):  # fmt: skip
        assert kind in kinds, kind


def test_the_adr_names_the_operations_log_and_the_log_holds_no_value_the_repository_may_not() -> None:
    [adr] = (REPO_ROOT / "docs" / "adr").glob("ADR-080-*.md")
    assert "**The operations log is `docs/ops-log/<YYYY-MM>.md` in this repository**" in adr.read_text(encoding="utf-8")
    rules = flat(OPS_LOG.read_text(encoding="utf-8"))
    assert "never holds an address, an account id, a key or a secret's value" in rules
    assert sorted(p.name for p in OPS_LOG.parent.iterdir()) == ["README.md"] or all(
        re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])\.md|README\.md", p.name) for p in OPS_LOG.parent.iterdir()
    )


# ---- every command named exists -----------------------------------------------------------------------------------


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def _options(parser: argparse.ArgumentParser) -> set[str]:
    return {o for a in parser._actions for o in a.option_strings}


def test_every_es_admin_command_a_runbook_names_exists_with_its_options() -> None:
    found = spans("es-admin ")
    assert len(found) > 20
    for span in found:
        words = span.split()[1:]
        parser = admin._parser()
        while words and (sub := _subparsers(parser)) and not words[0].startswith(("-", "<", "[")):
            assert words[0] in sub, span
            parser = sub[words.pop(0)]
        assert not _subparsers(parser), f"{span}: names a group, not a command"
        for word in (w.strip("[]…") for w in words if w.strip("[]").startswith("--")):
            for option in word.split("|"):  # RB-12's `--document|--url|…`: one of them
                assert option in _options(parser), (span, option)


def test_every_es_edge_command_a_runbook_names_exists_and_a_change_gives_its_reason() -> None:
    source = (REPO_ROOT / "ops" / "vm" / "lib" / "es_host" / "edge.py").read_text(encoding="utf-8")
    commands = set(re.findall(r'commands\.add_parser\("(\w+)"', source))
    found = [s for s in spans("sudo es-edge ")]
    assert len(found) > 5
    for span in found:
        command = span.split()[2]
        assert command in commands, span
        if command in {"block", "unblock", "shut", "resume"}:
            assert "--reason <text>" in span, span


def test_every_python_module_a_runbook_runs_exists_and_has_a_main() -> None:
    named = " ".join([*(text(rb) for rb in IDS), (RUNBOOKS / "README.md").read_text(encoding="utf-8")])
    modules = set(re.findall(r"python -m (es\.ops\.[a-z_]+)", flat(named)))
    assert {"es.ops.admin", "es.ops.triggers", "es.ops.window_ladder", "es.ops.ledger_month",
            "es.ops.migrate_and_gate"} <= modules  # fmt: skip
    for module in modules:
        assert callable(importlib.import_module(module).main), module


def test_every_psql_a_runbook_runs_names_the_database_and_its_owner() -> None:
    """The `db` container's database is `es` (`compose.prod.yaml`'s `POSTGRES_DB`); psql would otherwise pick the role's
    name, a database that does not exist."""
    compose = (REPO_ROOT / "compose.prod.yaml").read_text(encoding="utf-8")
    assert re.search(r"POSTGRES_USER: es_owner\b", compose) and re.search(r"POSTGRES_DB: es\b", compose)
    found = [s for s in spans("compose exec db psql")]
    assert found
    for span in found:
        assert re.match(r"compose exec db psql -U es_owner -d es( |$)", span), span


# ---- nothing the repository may not hold (I-8, K13) -----------------------------------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3}\.){3}\d{1,3}(?![\d.])")
_SERVICE_ACCOUNT = re.compile(r"es-[a-z]+(-[a-z]+)*@<project>\.iam\.gserviceaccount\.com")  # es-vm-sa@ (Q-108)


def test_the_placeholder_account_pattern_takes_hyphenated_ids_and_leaves_a_real_address() -> None:
    real = "someone" + "@" + "example.com"
    for account in ("es-app", "es-vm-sa", "es-ci-sa"):
        assert _SERVICE_ACCOUNT.sub("", f"`{account}@<project>.iam.gserviceaccount.com`") == "``"
    assert _EMAIL.search(_SERVICE_ACCOUNT.sub("", f"es-vm-sa@<project>.iam.gserviceaccount.com and {real}"))


@pytest.mark.parametrize("path", [*(path_of(rb) for rb in IDS), RUNBOOKS / "README.md",
                                  REPO_ROOT / "ops" / "launch-checklist.md", OPS_LOG])  # fmt: skip
def test_no_runbook_holds_an_email_address_an_address_or_a_key(path: Path) -> None:
    body = _SERVICE_ACCOUNT.sub("", path.read_text(encoding="utf-8"))
    assert not _EMAIL.search(body), _EMAIL.search(body)
    assert {m.group(0) for m in _IPV4.finditer(body)} <= {"127.0.0.1"}  # the api's loopback in RB-3, no host's address
    assert not re.search(r"\b(sk-ant-|pa-[A-Za-z0-9_-]{20}|esk_[A-Za-z0-9]{8})", body)
