"""``es-eval``: evaluation's commands (spec Part 10 §10.6, §10.7, §10.14). Run it as ``make es-eval ARGS=...``, which
is ``PYTHONPATH=.:eval python -m es_eval``.

At M0 it validates golden files, reports spend against the stop rule and manages the 97-day text store. M1.8b adds
``s1 create|build|manifest|rematerialize``, ``plan``, ``export``, ``label`` and ``import`` (``es_eval.commands``);
the runs are M1.9's and M3.9's. M1.9 adds ``draft``, ``review`` and ``determinism`` (``es_eval.searcheval``).
``early-vm`` is M1.11's early measurement (``es_eval.early_vm``); ``replay`` is M1.10's ``eval-replay``
(``es_eval.replay``); ``gsm`` is M2.1's GS-M report (``es_eval.gsm``, no vendor call); ``settle`` is the
operator's screen for answer labels that disagree (``es_eval.labels``, M3.8), and ``settle-model run|import`` the
model's three blind reads that settle them until the operator does (``es_eval.settlemodel``, M4c.10d; Claude Code
sessions under the operator's login, no API spend); ``answers estimate`` prints what M3.9's
pass 1 or 2 may cost (``es_eval.answerpass``), and its other steps run the passes (``es_eval.passone``,
``es_eval.passtwo``); its ``r6-*`` steps run R6 and write the launch gate report (``es_eval.rsix``, M4c.7c).
``theta`` is §7.1's monitor θ procedure (``es_eval.theta``, M4a.2; Voyage and Luna, run at
M4c.7). Only those steps, ``theta``,
``draft`` (Luna), ``determinism`` and ``s1 build`` (Voyage) call a vendor, through the gates of ``es_eval.judges``,
``es_eval.answerrun`` and ``es_eval.s1``, with the key from the operator's environment file.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from es.clock import SYSTEM_CLOCK, Clock
from es.shell.safety import DirectoryStore, install_store
from es_eval import (
    answerpass,
    cpubench,
    early_vm,
    floors,
    gaterun,
    golden,
    growth,
    gsm,
    gsmlabel,
    labels,
    passone,
    passtwo,
    postsnapshot,
    recordings,
    replay,
    rerankgate,
    rhoprod,
    rsix,
    runmeasures,
    runreport,
    settlemodel,
    spend,
    store,
    theta,
    vmbench,
)
from es_eval import commands as tools

__all__ = ["main"]

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "golden"
# Commands with steps of their own.
STEPPED: Mapping[str, Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {
    "answers": {**answerpass.RUN_STEPS, **passone.RUN_STEPS, **passtwo.RUN_STEPS, **rerankgate.RUN_STEPS,
                **floors.RUN_STEPS, **runmeasures.RUN_STEPS,
                **gsmlabel.RUN_STEPS, **runreport.RUN_STEPS, **rsix.RUN_STEPS},
    "ci-slice": recordings.RUN_STEPS,
    "grow": growth.RUN_STEPS, "gs-u": postsnapshot.RUN_STEPS, "replay": replay.RUN_STEPS,
}  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="es-eval", description="Episteme search evaluation (offline)")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="validate golden files (tier 1 of §10.12)")
    validate.add_argument("paths", nargs="*", type=Path, help="files or directories (default: eval/golden)")
    commands.add_parser("spend", help="the ledger's total against the stop rule (§10.14)")
    cache = commands.add_parser("cache", help="the 97-day evaluation text store (§10.6)")
    cache.add_argument("action", choices=["purge", "list"])
    cache.add_argument("--dir", type=Path, default=None, help="the store's directory (default: the user cache)")
    early_vm.add_commands(commands)
    vmbench.add_commands(commands)
    cpubench.add_commands(commands)
    rhoprod.add_commands(commands)
    tools.add_commands(commands)
    gaterun.add_commands(commands)
    recordings.add_commands(commands)
    postsnapshot.add_commands(commands)
    growth.add_commands(commands)
    replay.add_commands(commands)
    gsm.add_commands(commands)
    labels.add_commands(commands)
    settlemodel.add_commands(commands)
    theta.add_commands(commands)
    steps = answerpass.add_commands(commands)
    passone.add_commands(steps)
    passtwo.add_commands(steps)
    rerankgate.add_commands(steps)
    floors.add_commands(steps)
    runmeasures.add_commands(steps)
    gsmlabel.add_commands(steps)
    runreport.add_commands(steps)
    rsix.add_commands(steps)
    return parser


def _validate(paths: Sequence[Path]) -> int:
    found: dict[str, list[golden.Problem]] = {}
    for path in paths or [GOLDEN_DIR]:
        if path.is_dir():
            found.update({f"{path}/{name}": problems for name, problems in golden.validate_tree(path).items()})
        else:
            problems = golden.validate_file(path)
            if problems:
                found[str(path)] = problems
    for name, problems in found.items():
        for problem in problems:
            print(f"{name}: {problem}")
    print("golden: clean" if not found else f"golden: {sum(map(len, found.values()))} problem(s)")
    return 1 if found else 0


def _spend() -> int:
    spent = spend.SpendLedger().spent()
    room = spend.CAP_USD - spend.HELD_RESERVE_USD - spent
    print(f"spent ${spent}; held reserve ${spend.HELD_RESERVE_USD}; cap ${spend.CAP_USD}; room ${room}")
    print(f"cut order: {', '.join(spend.CUT_ORDER)}")
    return 0


def _cache(action: str, directory: Path | None, clock: Clock) -> int:
    texts = store.text_store(directory, clock)
    if action == "purge":
        removed = texts.purge()
        print(f"purged {len(removed)} copy(ies) at or past 97 days from fetch")
        return 0
    for key in texts.keys():  # noqa: SIM118 (a CopyCache, not a dict)
        entry = texts.entry(key)
        state = "expired" if entry is None or texts.expired(entry) else "readable"
        fetched = entry.fetched_at.isoformat() if entry else "unknown"
        print(f"{key}\t{fetched}\t{state}")
    return 0


@contextmanager
def scratch_safety_records() -> Iterator[Path]:
    """An evaluation database is throwaway and never restored, so the safety records its restrictions write (the
    replay's injected suppressions, a registry load's opt-outs, ingest's automatic ones; Part 03 §3.11.1) go to a
    scratch directory for the command's life, never to the bucket."""
    with tempfile.TemporaryDirectory(prefix="es-eval-safety-") as root:
        install_store(DirectoryStore(root))
        try:
            yield Path(root)
        finally:
            install_store(None)


def main(argv: Sequence[str] | None = None, clock: Clock = SYSTEM_CLOCK) -> int:
    with scratch_safety_records():
        return _main(argv, clock)


def _main(argv: Sequence[str] | None, clock: Clock) -> int:  # noqa: PLR0911, PLR0912 -- one return a step
    args = _parser().parse_args(argv)
    if args.command == "validate":
        return _validate(args.paths)
    if args.command == "spend":
        return _spend()
    if args.command == "early-vm":
        return early_vm.command(args, clock)
    if args.command == "bench":
        return vmbench.command(args, clock)
    if args.command == "cpu-bench":
        return cpubench.command(args, clock)
    if args.command == "rho-prod":
        return rhoprod.command(args, clock)
    if args.command in tools.RUN_STEPS:
        return tools.RUN_STEPS[args.command](args, clock)
    if args.command in STEPPED:
        return STEPPED[args.command][args.step](args, clock)
    if args.command == "theta":
        return theta.command(args, clock)
    if args.command == "settle":
        return labels.settle_command(args, clock)
    if args.command == "settle-model":
        return settlemodel.command(args, clock)
    if args.command in gsm.RUN_STEPS:
        return gsm.RUN_STEPS[args.command](args, clock)
    if args.command in gaterun.RUN_STEPS:
        return gaterun.RUN_STEPS[args.command](args, clock)
    if args.command in ("s1", "plan", "export", "label", "import"):
        return tools.command(args, clock)
    return _cache(args.action, args.dir, clock)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
