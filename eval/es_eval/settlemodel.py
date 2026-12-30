"""Answer labels settled by the model until the operator settles them (spec Part 10 §10.10 and §10.7 as amended by
Q-113; REQ-D3-11, REQ-F3-13, REQ-F3-15; M4c.10d, ADR-090).

A disagreement the two labelers left (``disagreements.jsonl``, ``es_eval.labels.write_packets``) is the operator's to
settle with ``es-eval settle``. Until the operator does, three blind reads by Claude Opus 5.5 at ``xhigh`` settle it:

- :func:`run` (``es-eval settle-model run --dir DIR``): for each packet that neither the operator
  (``settlements.jsonl``) nor the model (``model-settlements.jsonl``) has settled, three fresh print-mode Claude Code
  sessions, built by ``es_eval.reference``'s ``session_command``, ``session_environment`` and ``run_session`` under the
  refusals of ``es-eval label``: the HUMAN-H5 marker's model-improvement record (``check_marker``), no Anthropic key in
  the sessions' environment (``check_environment``) and none, nor an ``apiKeyHelper``, in the Claude Code user
  settings (``check_settings``). **Blind**: :func:`prompt_for` shows the sentence and its cited passages, nothing else,
  through the payload audit (``es_eval.audit.settlement_payload``) with the labelers' roles, models and prompts, the
  judge's model, the answering model, the work directory's run id, the item id, the rendered labels and any
  ``--forbid`` string forbidden
  (:func:`forbidden_of`). Each read is one JSON answer under :data:`READ_SCHEMA` (the sentence label), written whole or
  not at all to ``DIR/model-reads/<packet>-r<n>.json``, so a stopped run resumes; a session that errs or answers
  outside the schema is kept aside (``.err``) and runs again on the next pass; one that exits non-zero (a usage limit,
  a lost login) is kept aside with its exit and stderr, and stops the loop.
- :func:`import_reads` (``es-eval settle-model import --dir DIR [--reads FILE]``): reads the results of ``run``, or a
  reads file, and refuses, at the first, any read that is not a fresh session (its own ``session_id``) answering as
  Opus 5.5 at ``xhigh`` under :data:`READ_SCHEMA` with a prompt hash equal to the one :func:`prompt_for` builds for
  its packet now, so the labeler value's ``@<prompt>`` is the prompt actually used. A packet with its three reads gets
  one :class:`~es_eval.labels.ModelSettlement` appended to ``model-settlements.jsonl`` (``labels.model_settled``: the
  label two give, or unsettled); one with fewer stays as it was. A row is never rewritten.

**The read schema** (``es-model-read/1``). A file of ``run`` is one JSON object; a reads file is JSON lines of the same
object, one a read::

    {"schema": "es-model-read/1", "item_id": "<the packet's>", "unit": <the packet's>, "sentence_sha256": "<the
     packet's>", "read": 1 | 2 | 3, "prompt_version": "settle-model-1", "prompt_sha256": "<SHA-256 of the exact prompt
     text, instructions and input, given on stdin>", "model_requested": "claude-opus-5-5", "effort": "xhigh",
     "read_at": "<UTC instant>", "session": <the session's own JSON output of ``claude -p --output-format json``:
     ``session_id``, ``modelUsage``, ``structured_output`` or ``result``, ``is_error``, ``subtype``>}

Reads, prompts and packets hold article text, so they live outside git (``outside_git``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import jsonschema

from es.clock import SYSTEM_CLOCK, Clock
from es_eval import reference
from es_eval.audit import ClaudeOutput, PacketPassage, settlement_payload
from es_eval.fingerprint import Prompt
from es_eval.judges import ROLES
from es_eval.labels import (
    JUDGE,
    LABELERS,
    LABELS,
    MODEL_SETTLER,
    PROMPTS,
    READS,
    SETTLE_MODEL_PROMPT,
    Disagreement,
    ModelRead,
    ModelSettlement,
    Settlement,
    _said,
    append_model_settlement,
    model_settled,
    outside_git,
    read_model_settlements,
    read_packets,
    read_settlements,
)
from es_eval.reference import EFFORT, MARKER, MODEL, LabelRefusedError, Runner, SessionFailedError

__all__ = [
    "READ_SCHEMA",
    "READ_SCHEMA_ID",
    "SettleRun",
    "add_commands",
    "command",
    "forbidden_of",
    "import_reads",
    "prompt_for",
    "prompt_of",
    "run",
]

READ_SCHEMA_ID: Final = "es-model-read/1"
READ_SCHEMA: Final[Mapping[str, Any]] = {
    "type": "object", "additionalProperties": False, "required": ["label"],
    "properties": {"label": {"type": "string", "enum": list(LABELS)}},
}  # fmt: skip
READS_DIR: Final = "model-reads"


def prompt_of() -> Prompt:
    path = Path(__file__).resolve().parents[1] / "prompts" / f"{SETTLE_MODEL_PROMPT}.md"
    return Prompt(SETTLE_MODEL_PROMPT, path.read_text(encoding="utf-8"))


def forbidden_of(packet: Disagreement, extra: Iterable[str] = ()) -> tuple[str, ...]:
    """What a blind read never sees: the labelers' roles, models and prompts, the judge's model and prompt, the item
    id, each label as the operator's screen renders it, and ``extra`` (the answering model, a run id)."""
    roles = (*LABELERS, JUDGE)
    said = [_said(label) for label in packet.labels.values() if label is not None]
    return (*roles, *(ROLES[r].model for r in roles), *(PROMPTS[r] for r in roles), packet.item_id, *said, *extra)


def prompt_for(packet: Disagreement, prompt: Prompt, forbidden: Iterable[str]) -> tuple[str, str]:
    """The exact text a read is given (the instructions, then the audited input) and its SHA-256."""
    audited = settlement_payload(
        prompt, ClaudeOutput("sentence", packet.sentence),
        [PacketPassage(n, text) for n, text in enumerate(packet.passages, start=1)], forbidden=forbidden,
    )  # fmt: skip
    text = f"{prompt.text}\n\n{audited.text}"
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def _key(packet: Disagreement | Settlement | ModelSettlement) -> tuple[str, int, str]:
    return packet.item_id, packet.unit, packet.sentence_sha256


def _name(packet: Disagreement) -> str:
    return f"{packet.item_id}-{packet.unit}-{packet.sentence_sha256[:12]}"


def _answer(session: Mapping[str, Any]) -> tuple[str, str]:
    """The read's sentence label and the model it answered as, or ``LabelRefusedError``."""
    output = reference._structured(session)
    try:
        jsonschema.validate(output, READ_SCHEMA)
    except jsonschema.ValidationError as exc:
        raise LabelRefusedError(f"not valid under the read schema ({exc.message})") from None
    return output["label"], reference._answered_model(session)


@dataclass
class SettleRun:
    read: list[str] = field(default_factory=list)  # <packet>-r<n>
    skipped: list[str] = field(default_factory=list)  # packets already settled, by the operator or the model
    failed: list[str] = field(default_factory=list)  # reads kept aside (``.err``), run again on the next pass
    error: str | None = None  # a session that exited non-zero: the loop stopped there


def run(
    directory: Path,
    *,
    marker: Path = MARKER,
    environment: Mapping[str, str] | None = None,
    runner: Runner | None = None,
    forbid: Iterable[str] = (),
    clock: Clock = SYSTEM_CLOCK,
) -> SettleRun:
    """Three blind reads of every packet of ``directory`` nobody has settled, resumable at any read."""
    env = reference.session_environment() if environment is None else dict(environment)
    session = runner or reference.run_session
    reference.check_marker(marker, clock)
    reference.check_environment(env)
    if "HOME" in env:
        reference.check_settings(Path(env["HOME"]))
    reads = outside_git(directory) / READS_DIR
    reads.mkdir(parents=True, exist_ok=True)
    done = {_key(s) for s in read_settlements(directory / "settlements.jsonl")}
    done |= {_key(s) for s in read_model_settlements(directory / "model-settlements.jsonl")}
    prompt, extra, result = prompt_of(), (*forbid, *_run_ids(directory)), SettleRun()
    for packet in read_packets(directory / "disagreements.jsonl"):
        if _key(packet) in done:
            result.skipped.append(_name(packet))
            continue
        text, sha = prompt_for(packet, prompt, forbidden_of(packet, extra))
        for n in range(1, READS + 1):
            target = reads / f"{_name(packet)}-r{n}.json"
            if target.exists():
                continue
            row: dict[str, Any] = {
                "schema": READ_SCHEMA_ID, "item_id": packet.item_id, "unit": packet.unit,
                "sentence_sha256": packet.sentence_sha256, "read": n, "prompt_version": prompt.version,
                "prompt_sha256": sha, "model_requested": MODEL, "effort": EFFORT,
                "read_at": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
            }  # fmt: skip
            try:
                output = session(reference.session_command(READ_SCHEMA), text, env)
            except SessionFailedError as exc:
                target.with_suffix(".err").write_text(json.dumps({**row, "error": str(exc), "exit": exc.returncode,
                                                                  "stderr": exc.stderr, "output": exc.stdout}),
                                                      encoding="utf-8")  # fmt: skip
                result.failed.append(target.stem)
                result.error = str(exc)
                return result
            try:
                row["session"] = json.loads(output)
                _answer(row["session"])
            except (json.JSONDecodeError, LabelRefusedError) as exc:
                target.with_suffix(".err").write_text(json.dumps({**row, "error": str(exc), "output": output}),
                                                      encoding="utf-8")  # fmt: skip
                result.failed.append(target.stem)
                continue
            partial = target.with_suffix(".part")
            partial.write_text(json.dumps(row, sort_keys=True), encoding="utf-8")
            partial.replace(target)  # whole or not at all
            result.read.append(target.stem)
    return result


def _run_ids(directory: Path) -> tuple[str, ...]:
    """The run id of the work directory the packets sit in (``<work>/h7``, ``<work>/run.json``), forbidden in every
    read without being named."""
    path = directory.parent / "run.json"
    found = json.loads(path.read_text(encoding="utf-8")).get("run_id") if path.exists() else None
    return (str(found),) if found else ()


def _rows(directory: Path, reads_file: Path | None) -> list[tuple[str, Any]]:
    if reads_file is None:
        return [
            (p.name, json.loads(p.read_text(encoding="utf-8"))) for p in sorted((directory / READS_DIR).glob("*.json"))
        ]
    lines = reads_file.read_text(encoding="utf-8").splitlines()
    return [(f"{reads_file.name} line {n}", json.loads(line)) for n, line in enumerate(lines, start=1) if line.strip()]


def _checked(row: Any, packets: Mapping[tuple[str, int, str], Disagreement], prompt: Prompt) -> ModelRead:
    """The read as recorded, or ``LabelRefusedError`` naming what is wrong with it (never its text)."""
    if not isinstance(row, Mapping) or row.get("schema") != READ_SCHEMA_ID:
        raise LabelRefusedError(f"not a read of the schema {READ_SCHEMA_ID}")
    packet = packets.get((row.get("item_id"), row.get("unit"), row.get("sentence_sha256")))  # type: ignore[arg-type]
    if packet is None:
        raise LabelRefusedError("no packet of the directory holds this sentence")
    if row.get("read") not in range(1, READS + 1):
        raise LabelRefusedError(f"a read is numbered 1 to {READS}")
    if row.get("prompt_version") != prompt.version or row.get("effort") != EFFORT:
        raise LabelRefusedError(f"a read is of the prompt {prompt.version} at the effort {EFFORT}")
    if row.get("prompt_sha256") != prompt_for(packet, prompt, forbidden_of(packet))[1]:
        raise LabelRefusedError("its prompt is not the one the command builds for its packet")
    session = row.get("session")
    if not isinstance(session, Mapping):
        raise LabelRefusedError("it holds no session output")
    label, model = _answer(session)
    session_id = session.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise LabelRefusedError("its session records no session_id: a fresh session is recorded")
    try:
        datetime.fromisoformat(str(row.get("read_at")))
    except ValueError:
        raise LabelRefusedError("read_at is an instant") from None
    return ModelRead(label, model, row["effort"], row["read_at"], session_id, row["prompt_sha256"])


def import_reads(directory: Path, reads_file: Path | None = None, clock: Clock = SYSTEM_CLOCK) -> list[ModelSettlement]:
    """The model settlements of every packet whose three reads are in, appended to ``model-settlements.jsonl``, or
    ``LabelRefusedError`` at the first read that may not count."""
    outside_git(directory)
    packets = {_key(p): p for p in read_packets(directory / "disagreements.jsonl")}
    prompt = prompt_of()
    grouped: dict[tuple[str, int, str], dict[int, ModelRead]] = {}
    sessions: set[str] = set()
    for where, row in _rows(directory, reads_file):
        try:
            read = _checked(row, packets, prompt)
        except LabelRefusedError as exc:
            raise LabelRefusedError(f"{where}: refused: {exc}") from None
        key, n = (row["item_id"], row["unit"], row["sentence_sha256"]), row["read"]
        if read.session_id in sessions or n in grouped.get(key, {}):
            raise LabelRefusedError(f"{where}: refused: one fresh session a read, one read of each number a packet")
        sessions.add(read.session_id)
        grouped.setdefault(key, {})[n] = read
    path = directory / "model-settlements.jsonl"
    already = {_key(s) for s in read_model_settlements(path)}
    written = []
    for key, packet in packets.items():
        reads = grouped.get(key, {})
        if key in already or len(reads) < READS:
            continue  # fewer than three valid reads is not a settlement; a row is never rewritten
        ordered = tuple(reads[n] for n in range(1, READS + 1))
        settled = model_settled(packet, [r.label for r in ordered])
        row = ModelSettlement(*key, MODEL_SETTLER, prompt.version, ordered, settled,
                              clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"))  # fmt: skip
        append_model_settlement(path, row)
        written.append(row)
    return written


# ---- the command -----------------------------------------------------------------------------------------------------


def add_commands(commands: Any) -> None:
    command_ = commands.add_parser("settle-model", help="three blind Opus 5.5 reads settle the labelers' disagreements "
                                                        "until the operator does (Q-113)")  # fmt: skip
    steps = command_.add_subparsers(dest="settle_step", required=True)
    one = steps.add_parser("run", help="three fresh sessions a packet nobody has settled (the operator's login)")
    one.add_argument("--dir", type=Path, required=True, help="the packets' directory, outside git")
    one.add_argument("--marker", type=Path, default=MARKER, help="the HUMAN-H5 marker")
    one.add_argument("--forbid", action="append", default=[], help="a string no read may see (the run id), repeated")
    two = steps.add_parser("import", help="the reads in, the two-of-three rule applied")
    two.add_argument("--dir", type=Path, required=True, help="the packets' directory, outside git")
    two.add_argument("--reads", type=Path, default=None, help="a reads file (es-model-read/1, JSON lines)")


def command(args: argparse.Namespace, clock: Clock) -> int:
    if args.settle_step == "run":
        from es.config.llm import load_llm  # noqa: PLC0415 -- the answering model, forbidden in every read

        done = run(args.dir, marker=args.marker, forbid=(*args.forbid, load_llm().model), clock=clock)
        print(f"settle-model: {len(done.read)} read(s) taken, {len(done.skipped)} packet(s) already settled, "
              f"{len(done.failed)} kept aside (.err, run again next pass)")  # fmt: skip
        if done.error is not None:
            print(f"settle-model: stopped on a failed session, rerun to resume: {done.error}")
        return 1 if done.failed else 0
    written = import_reads(args.dir, args.reads, clock)
    settled = sum(r.settled is not None for r in written)
    print(f"settle-model import: {len(written)} packet(s) recorded as {MODEL_SETTLER}: {settled} settled, "
          f"{len(written) - settled} left unsettled (no two reads alike)")  # fmt: skip
    return 0
