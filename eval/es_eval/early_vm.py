"""``es-eval early-vm``: the throwaway VM of the early measurement, from gate to deletion (spec Part 05 §5.12.2; Part 11
§11.4.6 and §11.8 H20; REQ-C2-29; Q-78; ticket M1.11's ``Production mutations`` line).

``run`` is the one scripted path, under the operator's own ``gcloud`` login on the build machine, and in this order:

1. **Gate** (M1.11 AC-3, M1.11a deliverable 5): both items of M1.11a's ``Gate status`` (the operator's decision and
   the pre-authorization of 2026-12-07T17:34:54Z, at most two VMs) and items 1 and 2 of the HUMAN-H20 marker are
   ticked; fewer than ``LEAVE_RUNS`` VMs were created under that pre-authorization (the lifecycle records); no VM
   report dated after it is committed (the leave then has expired); and at least ``DEADLINE_S`` plus ``DAY_MARGIN_S``
   remain in the UTC day, so no VM outlives its creation day. Otherwise nothing runs at all; then the project must
   have the Compute Engine API on (a read), or nothing is created.
2. **Pre-state**: the project's instance and disk lists.
3. **Create** one e2-standard-2 (Part 09 §9.1's class) in ``us-central1``, Debian 13, Shielded VM, project SSH keys
   blocked (``gcloud compute ssh`` then keys the instance only), no service account and no scopes (no cloud credential
   on the VM, I-8), one pd-balanced boot disk (Part 09 §9.2's type) deleted with the instance.
4. **Copy** ``git archive HEAD`` of ``BUNDLE`` only: code, the generator and its configuration, FakeVoyage, the
   tokenizer file; never a secret, a key or article text (the list is recorded; ``bundle_files`` refuses a forbidden
   path).
5. **Run** ``remote`` on the VM: the db image of ``docker/db/Dockerfile`` with ``ops/postgresql.conf`` on the disk,
   ``migrate``, ``synthetic.load`` at the design point, ``bench.measure`` with the cold-cache eviction; results fetched.
6. **Delete** the instance and its disk, always (a ``finally``, also when the create command itself failed but the
   instance exists), retried; then the post-delete lists must show neither. A delete that still fails prints the
   instance's name and the command that deletes it.

The run on the VM is detached from the SSH session (``setsid``), so a dropped connection never stops it; polling retries
a failed SSH call and gives up after ``DEADLINE_S``, which deletes the VM like any other failure.

The lifecycle record (``eval/results/early-vm-<date>[-<n>].json``; commands with local paths reduced to their file
names; the archived commit) and the report (``eval/reports/early-vm-<date>[-<n>].json`` with its Markdown summary) are
written from what happened, with every time from ``es.clock``; neither ever replaces an earlier file (the next free
``-<n>`` is taken, and a file that appears meanwhile is refused).
"""

from __future__ import annotations

import asyncio
import json
import platform
import re
import shlex
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from es.clock import SYSTEM_CLOCK, Clock
from es_eval.bench import build_report, measure, render_markdown
from es_eval.synthetic import Corpus, corpus_hash, load

__all__ = ["BUNDLE", "GateError", "Lifecycle", "bundle_files", "gate_problems", "remote_script"]

ROOT = Path(__file__).resolve().parents[2]
TICKET = "docs/tickets/26b_M1.11a__benchmark-outcomes-lexical-tail-idle-snapshot-vm-rerun.md"
MARKER = "docs/tickets/20_HUMAN-H20__early-gcp-project-and-throwaway-vm.md"
# The leave (ledger GATE DECISIONS, kind pre-authorization, "Yes, up to two more"): at most two further VMs, each
# created and deleted the same UTC day; it expires when a measurement succeeds (a VM report is committed).
LEAVE_AT = "2026-12-07T17:34:54Z"
LEAVE_RUNS = 2
LABEL = "m1-11a"
BUNDLE = (
    "es",
    "config",
    "data/tokenizers",
    "docker/db",
    "ops/postgresql.conf",
    "eval/es_eval",
    "tests/__init__.py",
    "tests/fakes",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
)
_FORBIDDEN = re.compile(
    r"(^|/)(\.secrets|\.env[^/]*|credentials?[^/]*|[^/]*\.(pem|key|p12))(/|$)|^eval/(golden|results)/"
)
MACHINE, DISK_TYPE, DISK_GB, IMAGE = "e2-standard-2", "pd-balanced", 60, ("debian-13", "debian-cloud")
DB = "es-bench-db"
EVICT = f"sudo docker restart {DB} && sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'"
POLL_S = 60
DEADLINE_S = 6 * 3600  # the remote run: the load and both passes take about 2 h on the class (estimate)
# Creation to the remote run's start (the SSH wait, up to 20 x 15 s, and the copy), then the fetch and the delete
# with its retries: the rest of a VM's life beyond DEADLINE_S, generously.
DAY_MARGIN_S = 3600
DELETE_TRIES = 3

type Runner = Callable[[Sequence[str]], str]


class GateError(RuntimeError):
    """The run may not start: the gate is not ticked, or the project is not ready."""


def _block(text: str, heading: str) -> str:
    """The lines of ``text`` from the line holding ``heading`` up to the next heading or blank line."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if heading in line), None)
    if start is None:
        return ""
    out: list[str] = []
    for line in lines[start + 1 :]:
        if not line.strip() or line.startswith("#") or (line.startswith("- **") and out):
            break
        out.append(line)
    return "\n".join(out)


def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def vms_under_leave(root: Path = ROOT) -> list[str]:
    """The lifecycle records of VMs created under the leave (``created_at``, or a deletion, after ``LEAVE_AT``)."""
    out = []
    for path in sorted((root / "eval" / "results").glob("early-vm-*.json")):
        record = _json(path)
        at = str(record.get("created_at") or (record.get("deleted_at") and record.get("started_at")) or "")
        if at > LEAVE_AT:
            out.append(path.name)
    return out


def reports_after_leave(root: Path = ROOT) -> list[str]:
    """The VM reports (``eval/reports/early-vm-*.json`` of the VM class) of a VM created after ``LEAVE_AT``."""
    out = []
    for path in sorted((root / "eval" / "reports").glob("early-vm-*.json")):
        vm = _json(path).get("vm", {})
        if vm.get("class") == MACHINE and str(vm.get("created_at", "")) > LEAVE_AT:
            out.append(path.name)
    return out


def gate_problems(root: Path = ROOT, now: datetime | None = None) -> list[str]:
    """Why the run may not start (empty when it may): M1.11a's ``Gate status`` items and H20's items 1 and 2 must all
    be ticked (``- [x]``), which only the operator's recorded words do (BM-GATE-05); the leave's two VMs must not be
    spent, nor the leave expired by a committed report; and with ``now``, the UTC day must hold the whole run."""
    problems = []
    ticket = _block((root / TICKET).read_text(encoding="utf-8"), "**Gate status:**")
    items = re.findall(r"^\s*- \[( |x)\]", ticket, re.M)
    if len(items) < 2 or " " in items:
        problems.append(f"{TICKET}: the Gate status items are not all ticked")
    checklist = _block((root / MARKER).read_text(encoding="utf-8"), "## Checklist")
    marks = re.findall(r"^- \[( |x)\]", checklist, re.M)
    if len(marks) < 2 or " " in marks[:2]:
        problems.append(f"{MARKER}: items 1 and 2 are not ticked")
    spent = vms_under_leave(root)
    if len(spent) >= LEAVE_RUNS:
        problems.append(f"the leave of {LEAVE_AT} allows {LEAVE_RUNS} VMs and {len(spent)} were created: {spent}")
    reports = reports_after_leave(root)
    if reports:
        problems.append(f"the leave of {LEAVE_AT} expired: a VM report is committed ({reports})")
    if now is not None:
        midnight = datetime(now.year, now.month, now.day, tzinfo=now.tzinfo) + timedelta(days=1)
        left = (midnight - now).total_seconds()
        if left < DEADLINE_S + DAY_MARGIN_S:
            problems.append(
                f"{int(left)} s remain in the UTC day, under the run's {DEADLINE_S + DAY_MARGIN_S} s: a VM created now "
                "could outlive its creation day"
            )
    return problems


def free_stem(directory: Path, date: str, suffixes: Sequence[str]) -> Path:
    """``directory/early-vm-<date>``, or ``-2``, ``-3`` … the first stem none of whose ``suffixes`` files exists."""
    n = 1
    while True:
        stem = directory / (f"early-vm-{date}" if n == 1 else f"early-vm-{date}-{n}")
        if not any(stem.with_name(stem.name + suffix).exists() for suffix in suffixes):
            return stem
        n += 1


def write_new(path: Path, text: str) -> None:
    """Write ``path``, refusing one that exists (an earlier record or report is never replaced)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text)


def bundle_files(root: Path = ROOT, runner: Runner | None = None) -> list[str]:
    """The committed files ``git archive HEAD`` copies (``BUNDLE`` only); refuses a forbidden path."""
    run = runner or _run
    files = run(["git", "-C", str(root), "ls-tree", "-r", "--name-only", "HEAD", "--", *BUNDLE]).split()
    bad = [f for f in files if _FORBIDDEN.search(f)]
    if bad:
        raise GateError(f"the bundle would copy forbidden paths: {bad}")
    return files


def remote_script(documents: int, seed: int) -> str:
    """What runs on the VM, in its home directory, after the bundle is unpacked into ``es/``."""
    owner = "postgresql://es_owner@127.0.0.1:55432/es"
    return "\n".join(
        [
            "set -euxo pipefail",
            "sudo apt-get update -q && sudo apt-get install -yq docker.io curl",
            "curl -LsSf https://astral.sh/uv/install.sh | sh && export PATH=$HOME/.local/bin:$PATH",
            "cd es && sudo mkdir -p /srv/pgdata",
            "sudo docker build -f docker/db/Dockerfile -t es-db:bench .",
            f"sudo docker run -d --name {DB} --shm-size 1g -p 127.0.0.1:55432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust "
            "-e POSTGRES_USER=es_owner -e POSTGRES_DB=es -v /srv/pgdata:/var/lib/postgresql es-db:bench",
            "uv sync --locked",
            f"for i in $(seq 1 90); do sudo docker exec {DB} pg_isready -h 127.0.0.1 -U es_owner -d es && break; "
            "sleep 2; done",
            f"ES_DATABASE_URL={owner} uv run --no-sync python -m es.ops.migrate_and_gate",
            "PYTHONPATH=.:eval uv run --no-sync python -m es_eval early-vm remote "
            f"--documents {documents} --seed {seed} --out ../results.json --evict {shlex.quote(EVICT)}",
        ]
    )


# The run outlives the SSH session: its own session, no inherited stdin, stdout or stderr
DETACHED = "nohup setsid bash -c 'bash run.sh > run.log 2>&1; echo $? > done' < /dev/null > /dev/null 2>&1 &"


def _local_names(command: Sequence[str]) -> list[str]:
    """A command as the record keeps it: a local absolute path becomes its file name (no home directory committed)."""
    return [Path(a).name if a.startswith("/") else a for a in command]


def _run(command: Sequence[str]) -> str:
    # gcloud and git with arguments this module builds; nothing comes from a request or a document
    return subprocess.run(list(command), check=True, capture_output=True, text=True).stdout  # noqa: S603


@dataclass
class Lifecycle:
    project: str
    zone: str = "us-central1-a"
    documents: int = 1_060_000
    seed: int = 1
    runner: Runner = _run
    clock: Clock = SYSTEM_CLOCK
    sleep: Callable[[float], None] = time.sleep
    root: Path = ROOT
    record: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return "es-early-vm-" + str(self.record["started_at"])[:10]

    def _now(self) -> str:
        return self.clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")

    def _gcloud(self, *args: str) -> str:
        command = ["gcloud", *args, "--project", self.project]
        self.record.setdefault("commands", []).append(" ".join(_local_names(command)))
        return self.runner(command)

    def _lists(self) -> dict[str, list[str]]:
        out = {}
        for kind in ("instances", "disks"):
            rows = json.loads(self._gcloud("compute", kind, "list", "--format=json(name)") or "[]")
            out[kind] = sorted(str(r["name"]) for r in rows)
        return out

    def preflight(self) -> None:
        problems = gate_problems(self.root, self.clock.now())
        if problems:
            raise GateError("; ".join(problems))
        enabled = self._gcloud(
            "services",
            "list",
            "--enabled",
            "--filter=config.name=compute.googleapis.com",
            "--format=value(config.name)",
        )
        if "compute.googleapis.com" not in enabled:
            raise GateError(
                f"the Compute Engine API is not enabled in {self.project}: enabling it is the operator's act"
            )

    def run(self, out_dir: Path) -> dict[str, Any]:
        self.record = {"started_at": self._now(), "project_recorded": "yes", "zone": self.zone}
        self.preflight()
        self.record["bundle"] = files = bundle_files(self.root, self.runner)
        self.record["commit"] = self.runner(["git", "-C", str(self.root), "rev-parse", "HEAD"]).strip()
        self.record["pre"] = pre = self._lists()
        if self.name in pre["instances"] + pre["disks"]:
            raise GateError(f"{self.name} already exists in the project: delete it, or run on another UTC day")
        created = attempted = False
        try:
            attempted = True
            self._gcloud(
                "compute",
                "instances",
                "create",
                self.name,
                "--zone",
                self.zone,
                "--machine-type",
                MACHINE,
                "--image-family",
                IMAGE[0],
                "--image-project",
                IMAGE[1],
                "--boot-disk-type",
                DISK_TYPE,
                "--boot-disk-size",
                f"{DISK_GB}GB",
                "--boot-disk-auto-delete",
                "--no-service-account",
                "--no-scopes",
                "--shielded-secure-boot",
                "--shielded-vtpm",
                "--shielded-integrity-monitoring",
                "--metadata",
                "block-project-ssh-keys=TRUE",
                "--labels",
                f"purpose=early-measurement,ticket={LABEL}",
            )
            created = True
            self.record["created_at"] = self._now()
            self._remote(files, out_dir)
        finally:
            if attempted:
                self._delete(created)
        return self.record

    def _delete(self, created: bool) -> None:
        """Delete the instance and its disk (retried), then take the post-delete lists. A create that failed is
        checked against the instance list first: gcloud can fail while the instance still comes up."""
        try:
            exists = created or self.name in self._lists()["instances"]
            for attempt in range(1, DELETE_TRIES + 1):
                if not exists:
                    break
                try:
                    self._gcloud(
                        "compute",
                        "instances",
                        "delete",
                        self.name,
                        "--zone",
                        self.zone,
                        "--quiet",
                        "--delete-disks=all",
                    )
                    self.record["deleted_at"] = self._now()
                    break
                except subprocess.CalledProcessError:
                    if attempt == DELETE_TRIES:
                        raise
                    self.sleep(30)
            self.record["post"] = post = self._lists()
            self.record["deleted"] = self.name not in post["instances"] + post["disks"]
        except Exception:
            self.record["deleted"] = False
            print(
                f"early-vm: {self.name} in {self.zone} may still exist and bill; delete it with: gcloud compute "
                f"instances delete {self.name} --zone {self.zone} --delete-disks=all --project <the H20 project>"
            )
            raise

    def _ssh(self, command: str) -> str:
        return self._gcloud("compute", "ssh", self.name, "--zone", self.zone, "--quiet", "--command", command)

    def _poll(self) -> str:
        """The remote run's exit status, polled; an SSH failure is retried until ``DEADLINE_S``."""
        for _ in range(DEADLINE_S // POLL_S):
            try:
                state = self._ssh("test -f done && cat done || echo running").strip()
            except subprocess.CalledProcessError:
                state = "running"
            if state != "running":
                return state
            self.sleep(POLL_S)
        raise RuntimeError(f"the remote run did not finish within {DEADLINE_S} s")

    def _remote(self, files: Sequence[str], out_dir: Path) -> None:
        for _ in range(20):  # the instance takes a minute to accept SSH
            try:
                self._ssh("true")
                break
            except subprocess.CalledProcessError:
                self.sleep(15)
        with tempfile.TemporaryDirectory() as scratch:
            bundle, script = Path(scratch) / "es.tar.gz", Path(scratch) / "run.sh"
            self.runner(
                ["git", "-C", str(self.root), "archive", "--prefix=es/", "-o", str(bundle), "HEAD", "--", *BUNDLE]
            )
            script.write_text(remote_script(self.documents, self.seed), encoding="utf-8")
            self._gcloud("compute", "scp", str(bundle), str(script), f"{self.name}:~", "--zone", self.zone, "--quiet")
        self.record["copied"] = {"archive": "es.tar.gz", "files": len(files), "script": "run.sh"}
        self._ssh("tar -xzf es.tar.gz && rm es.tar.gz")
        self._ssh(DETACHED)
        status = self._poll()
        out_dir.mkdir(parents=True, exist_ok=True)
        self._gcloud(
            "compute", "scp", f"{self.name}:~/run.log", str(out_dir / "run.log"), "--zone", self.zone, "--quiet"
        )
        if status != "0":
            raise RuntimeError(f"the remote run exited {status}: see {out_dir / 'run.log'}")
        self._gcloud(
            "compute",
            "scp",
            f"{self.name}:~/results.json",
            str(out_dir / "results.json"),
            "--zone",
            self.zone,
            "--quiet",
        )
        self.record["finished_at"] = self._now()


# ---- the commands ----------------------------------------------------------------------------------------------

VM_OWNER, VM_API = "postgresql://es_owner@127.0.0.1:55432/es", "postgresql://es_api@127.0.0.1:55432/es"


def add_commands(commands: Any) -> None:
    vm = commands.add_parser("early-vm", help="the early measurement on a throwaway VM (REQ-C2-29)")
    sub = vm.add_subparsers(dest="vm_command", required=True)
    run = sub.add_parser("run", help="gate, create, measure, delete, report (the operator's gcloud login)")
    run.add_argument("--project", required=True)
    run.add_argument("--zone", default="us-central1-a")
    remote = sub.add_parser("remote", help="load the synthetic corpus and measure (on the VM, or a local database)")
    remote.add_argument("--owner", default=VM_OWNER, help="the database as es_owner (fresh and migrated)")
    remote.add_argument("--api", default=VM_API, help="the same database as es_api")
    remote.add_argument("--out", type=Path, required=True)
    remote.add_argument("--evict", default=None, help="a command that restarts the database and drops the OS cache")
    remote.add_argument("--per-class", type=int, default=40)
    remote.add_argument("--cold", type=int, default=100)
    report = sub.add_parser("report", help="write the report from fetched results (and a lifecycle record)")
    report.add_argument("--results", type=Path, required=True)
    report.add_argument("--record", type=Path, default=None, help="absent: a local run, not the VM class")
    report.add_argument("--out", type=Path, default=None, help="default: eval/reports/early-vm-<date>")
    synth = sub.add_parser("hash", help="the corpus hash of a seed and size (no database)")
    for p in (run, remote, synth):
        p.add_argument("--documents", type=int, default=1_060_000)
        p.add_argument("--seed", type=int, default=1)


def vm_fields(record: dict[str, Any] | None) -> dict[str, Any]:
    if record is None:
        return {"class": "local Compose stack (not the VM class)", "deleted_same_day": "n/a"}
    created, deleted = record.get("created_at", ""), record.get("deleted_at", "")
    return {
        "class": MACHINE,
        "zone": record.get("zone"),
        "disk": f"{DISK_GB} GB {DISK_TYPE} boot disk",
        "image": f"{IMAGE[0]} ({IMAGE[1]})",
        "created_at": created,
        "deleted_at": deleted,
        "deleted_same_day": bool(record.get("deleted")) and bool(created) and created[:10] == deleted[:10],
        "pre_delete_lists": record.get("pre"),
        "post_delete_lists": record.get("post"),
        "copied": record.get("copied"),
    }


def write_report(results: dict[str, Any], record: dict[str, Any] | None, out: Path | None, date: str) -> Path:
    """The report's JSON and Markdown at ``out`` (default: the next free ``eval/reports/early-vm-<date>[-<n>]``);
    an existing file is refused, never replaced."""
    load = results["load"]
    corpus = {key: load[key] for key in ("documents", "seed", "corpus_hash", "seconds", "sizes")}
    corpus["platform"] = results.get("platform")
    report = build_report(date, vm_fields(record), corpus, results["measured"])
    path = out or free_stem(ROOT / "eval" / "reports", date, (".json", ".md"))
    write_new(path.with_name(path.name + ".json"), json.dumps(report, indent=1, default=str) + "\n")
    write_new(path.with_name(path.name + ".md"), render_markdown(report))
    return path


def command(
    args: Any,
    clock: Clock = SYSTEM_CLOCK,
    *,
    root: Path = ROOT,
    runner: Runner = _run,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    date = clock.now().strftime("%Y-%m-%d")
    if args.vm_command == "hash":
        print(corpus_hash(Corpus(args.documents, args.seed)))
        return 0
    if args.vm_command == "remote":
        corpus = Corpus(args.documents, args.seed)
        loaded = load(args.owner, corpus, clock.now())
        measured = asyncio.run(
            measure(args.api, args.owner, corpus, per_class=args.per_class, cold=args.cold, evict=args.evict)
        )
        machine = {
            "machine": platform.machine(),
            "numpy": np.__version__,
        }  # the hash's platform, to compare with ``hash``
        results = {"load": asdict(loaded), "platform": machine, "measured": measured}
        args.out.write_text(json.dumps(results, default=str), encoding="utf-8")
        return 0
    if args.vm_command == "report":
        results = json.loads(args.results.read_text(encoding="utf-8"))
        record = json.loads(args.record.read_text(encoding="utf-8")) if args.record else None
        print(write_report(results, record, args.out, date))
        return 0
    lifecycle = Lifecycle(args.project, args.zone, args.documents, args.seed, runner, clock, sleep, root)
    record_stem = free_stem(root / "eval" / "results", date, (".json",))
    raw = root / "build" / "early-vm" / record_stem.name.removeprefix("early-vm-")
    try:
        record = lifecycle.run(raw)
    except GateError as exc:
        print(f"early-vm: refused before any change: {exc}")
        print(json.dumps(lifecycle.record))
        return 2
    finally:
        if "pre" in lifecycle.record:  # past the gate: the project was read and a VM may exist; keep the record
            write_new(record_stem.with_name(record_stem.name + ".json"), json.dumps(lifecycle.record, indent=1) + "\n")
    results = json.loads((raw / "results.json").read_text(encoding="utf-8"))
    print(write_report(results, record, free_stem(root / "eval" / "reports", date, (".json", ".md")), date))
    return 0
