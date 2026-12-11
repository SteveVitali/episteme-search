"""Reference labeling with Claude Opus 5.5 sessions (spec Part 10 §10.8 "Reference labeling"; Part 02 §2.10;
REQ-F3-09 and REQ-F3-19, served here and stamped by M1.9; Q-56, Q-71; HUMAN-H5; M1.8b).

- :func:`export` (``es-eval export``) writes packets of 10 query-document pairs (720 pairs: 72 packets), in the judge
  view and a seeded random order, built through the payload audit (``es_eval.audit.relevance_payload``: no denied
  text, teasers of allowed teaser-only documents only). A packet may span queries, never holds a document twice, and
  holds the queries, the prompt and the documents, and nothing of a run: no run name, rank, score or judge label
  (:data:`PACKET_FIELDS`). A retest is exported under its own prefix, so its packets never collide with the first
  labels'. Packets hold article text, so they live outside any git
  working tree (refused inside one) and, like every copy, at most 97 days.
- :func:`label` (``es-eval label``) runs one fresh Claude Code session per packet (``claude -p --model
  claude-opus-5-5 --effort xhigh``, JSON output under the packet's ``--json-schema``, no tools, no saved session), one
  after another; it skips finished packets, so a rerun resumes, and stops at any packet boundary (``--limit``, the
  stop file, or an interrupt: each result is written whole or not at all). Before the first packet it refuses unless
  the HUMAN-H5 marker records the model-improvement setting off (or a Team or Enterprise account) with its date, and
  unless the sessions' environment and the Claude Code user settings under its home hold no Anthropic key and no
  ``apiKeyHelper`` (a key takes precedence over the login, and bills). The sessions get a constructed environment
  (home, user, a ``PATH`` to ``claude`` and ``node``), never the operator's shell's, so no key of the shell reaches
  them; ``--no-session-persistence`` keeps no transcript. A session that errs or answers outside the schema is kept
  aside (``<packet>.err``) and runs again on the next pass; one that exits non-zero (a usage limit, a lost login)
  is kept aside with its exit code and stderr, and stops the loop.
- :func:`import_results` (``es-eval import``) reads only JSON that is valid under the packet's schema and grades each of
  the packet's documents once, from a session that answered as Opus 5.5, and records for every packet the model string
  the session answered with, the effort and the packet's SHA-256 (:class:`PacketRecord`); a packet changed since its
  session is refused. :func:`import_reviews` does the same for draft-review packets (``es_eval.drafting``).
  :func:`check_retest` holds a retest to at least a day after the first labels.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import jsonschema

from es.clock import SYSTEM_CLOCK, Clock
from es.ops.copy_cache import CacheInsideRepositoryError, _inside_a_worktree
from es_eval.audit import JUDGE_WORDS, AuthoredItem, DocumentView, relevance_payload
from es_eval.fingerprint import Prompt

__all__ = [
    "EFFORT",
    "MARKER",
    "MODEL",
    "PACKET_FIELDS",
    "PACKET_SCHEMA",
    "LabelRefusedError",
    "PacketRecord",
    "Query",
    "ReferenceLabel",
    "SessionFailedError",
    "check_environment",
    "check_marker",
    "check_retest",
    "check_settings",
    "export",
    "grade_schema",
    "import_results",
    "import_reviews",
    "label",
    "session_command",
    "session_environment",
    "write_records",
]

PACKET_SCHEMA = "es-reference-packet/1"
PACKET_SIZE = 10
MODEL = "claude-opus-5-5"  # Claude Opus 5.5 (Q-56); the labeler string is reference:claude-opus-5.5-xhigh@<prompt>
EFFORT = "xhigh"
MARKER = Path(__file__).resolve().parents[2] / "docs" / "tickets" / "28_HUMAN-H5__opus-reference-labeling.md"
PACKET_FIELDS = frozenset(
    {"schema", "packet_id", "query_ids", "prompt_version", "prompt_sha256", "instructions", "input", "documents",
     "json_schema"}
)  # fmt: skip
REVIEW_SCHEMA_ID = "es-review-packet/1"
_ANSWERED = re.compile(r"claude-opus-5-5(-\d{8})?(\[[a-z0-9]+\])?")  # Opus 5.5, dated or with a context suffix
STOP_FILE = "STOP"
_SETTINGS = ("off", "Team", "Enterprise")
_KEY_NAME = re.compile(r"ANTHROPIC[A-Z0-9_]*(KEY|TOKEN)", re.IGNORECASE)
_KEY_VALUE = re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")


class LabelRefusedError(RuntimeError):
    """The reference sessions may not start, or a result may not be imported."""


class SessionFailedError(RuntimeError):
    """A ``claude`` session exited non-zero or ran out of time (a usage limit, a lost login): its exit and stderr are
    kept in ``<packet>.err`` and the loop stops, since the next packet's session would fail the same way."""

    def __init__(self, returncode: int | None, stderr: str, stdout: str = "") -> None:
        super().__init__(f"the session exited {returncode}: {stderr.strip()[-500:] or '(no stderr)'}")
        self.returncode, self.stderr, self.stdout = returncode, stderr, stdout


@dataclass(frozen=True)
class Query:
    """An authored golden query: its id, text and narrative (what counts as relevant, the as-of date)."""

    item_id: str
    text: str
    narrative: str


# ---- export -------------------------------------------------------------------------------------------------------


def _outside_git(directory: Path) -> Path:
    found = _inside_a_worktree(directory.resolve())
    if found is not None:
        raise CacheInsideRepositoryError(f"packets hold article text: {directory} is inside the git tree {found}")
    return directory


def grade_schema(document_ids: Sequence[str]) -> dict[str, Any]:
    """The packet's strict schema: one grade 0 to 3 for each of its documents."""
    item = {
        "type": "object", "additionalProperties": False, "required": ["document_id", "grade"],
        "properties": {"document_id": {"type": "string", "enum": list(document_ids)},
                       "grade": {"type": "integer", "enum": [0, 1, 2, 3]}},
    }  # fmt: skip
    return {
        "type": "object", "additionalProperties": False, "required": ["grades"],
        "properties": {"grades": {"type": "array", "minItems": len(document_ids), "maxItems": len(document_ids),
                                  "items": item}},
    }  # fmt: skip


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pack(pairs: Sequence[tuple[Query, DocumentView, str]]) -> list[list[tuple[Query, DocumentView, str]]]:
    """Pairs in order, 10 a packet, a document at most once a packet (a later pair waits for the next packet)."""
    packets: list[list[tuple[Query, DocumentView, str]]] = []
    pending = list(pairs)
    while pending:
        packet: list[tuple[Query, DocumentView, str]] = []
        held: list[tuple[Query, DocumentView, str]] = []
        for pair in pending:
            if len(packet) < PACKET_SIZE and all(pair[1].document_id != p[1].document_id for p in packet):
                packet.append(pair)
            else:
                held.append(pair)
        packets.append(packet)
        pending = held
    return packets


def export(
    queries: Iterable[tuple[Query, Sequence[DocumentView], Mapping[UUID, str]]],
    prompt: Prompt,
    directory: Path,
    *,
    seed: int,
    prefix: str = "ref",
    forbidden: Iterable[str] = (),
    words: Mapping[str, int] | None = None,
) -> dict[str, str]:
    """Write the query-document pairs as packets of 10 (a packet may span queries), each query's documents in a seeded
    random order. ``queries`` yields the query, the views read for it (``es_eval.audit.read_documents``, purpose
    relevance) and their ``url_key`` by document id. ``prefix`` names the packets (``retest`` for a retest). ``words``
    gives a query's judge-view length by its id (2,000 for a deep-detail query, as Luna saw it; 600 otherwise). Returns
    each packet's SHA-256 by packet id."""
    _outside_git(directory).mkdir(parents=True, exist_ok=True)
    banned = tuple(forbidden)
    pairs: list[tuple[Query, DocumentView, str]] = []
    for query, views, keys in queries:
        shuffled = sorted(views, key=lambda v: str(v.document_id))
        random.Random(f"{seed}:{query.item_id}").shuffle(shuffled)  # noqa: S311 -- an order, not a secret
        pairs += [(query, view, keys[view.document_id]) for view in shuffled]
    written: dict[str, str] = {}
    for n, packet_pairs in enumerate(_pack(pairs), start=1):
        by_query: dict[str, list[tuple[Query, DocumentView, str]]] = {}
        for pair in packet_pairs:
            by_query.setdefault(pair[0].item_id, []).append(pair)
        parts = []
        for group in by_query.values():
            query = group[0][0]
            item = AuthoredItem(query.item_id, f"{query.text}\nWhat counts as relevant: {query.narrative}")
            length = (words or {}).get(query.item_id, JUDGE_WORDS)
            parts.append(relevance_payload(prompt, item, [view for _q, view, _k in group], forbidden=banned,
                                           words=length).text)  # fmt: skip
        ids = [str(view.document_id) for _q, view, _k in packet_pairs]
        packet_id = f"{prefix}-{n:03d}"
        packet = {
            "schema": PACKET_SCHEMA, "packet_id": packet_id, "query_ids": list(by_query),
            "prompt_version": prompt.version, "prompt_sha256": prompt.sha256, "instructions": prompt.text,
            "input": "\n\n".join(parts),
            "documents": [{"document_id": i, "url_key": key, "query_id": q.item_id}
                          for i, (q, _view, key) in zip(ids, packet_pairs, strict=True)],
            "json_schema": grade_schema(ids),
        }  # fmt: skip
        path = directory / f"{packet_id}.json"
        path.write_text(json.dumps(packet, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        written[packet_id] = _sha256(path)
    return written


# ---- the checks before the first packet --------------------------------------------------------------------------


def check_marker(marker: Path, clock: Clock = SYSTEM_CLOCK) -> tuple[str, date]:
    """The HUMAN-H5 marker's setting and date, or ``LabelRefusedError`` (REQ-F3-19)."""
    text = marker.read_text(encoding="utf-8") if marker.exists() else ""
    setting = re.search(r"^- Model-improvement setting: `([^`]*)`", text, re.MULTILINE)
    recorded = re.search(r"^- Recorded on: `(\d{4}-\d{2}-\d{2})`", text, re.MULTILINE)
    if setting is None or setting.group(1) not in _SETTINGS or recorded is None:
        raise LabelRefusedError(
            f"refused: the HUMAN-H5 marker ({marker.name}) does not record the model-improvement setting off (or a "
            "Team or Enterprise account) with its date; the operator fills it before the first packet (REQ-F3-19)"
        )
    on = date.fromisoformat(recorded.group(1))
    if on > clock.now().date():
        raise LabelRefusedError(f"refused: the marker's date {on} is later than today")
    return setting.group(1), on


def check_environment(environment: Mapping[str, str]) -> None:
    """Refuse an environment holding an Anthropic key by name or by value (REQ-F3-19)."""
    named = sorted(name for name in environment if _KEY_NAME.search(name))
    shaped = sorted(name for name, value in environment.items() if _KEY_VALUE.search(value))
    if named or shaped:
        raise LabelRefusedError(
            f"refused: the sessions' environment holds an Anthropic key ({', '.join(named + shaped)}); a key takes "
            "precedence over the login and bills the API (REQ-F3-19)"
        )


def check_settings(home: Path) -> None:
    """Refuse Claude Code user settings under ``home`` that set an Anthropic key (in ``env``) or an ``apiKeyHelper``:
    the CLI reads them whatever the process environment holds (REQ-F3-19)."""
    path = home / ".claude" / "settings.json"
    if not path.exists():
        return
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise LabelRefusedError(f"refused: {path.name} under the sessions' home is not readable JSON") from None
    env = settings.get("env") if isinstance(settings, dict) else None
    if isinstance(settings, dict) and settings.get("apiKeyHelper"):
        raise LabelRefusedError("refused: the Claude Code user settings name an apiKeyHelper, which bills the API")
    if isinstance(env, dict):
        try:
            check_environment({str(k): str(v) for k, v in env.items()})
        except LabelRefusedError:
            raise LabelRefusedError(
                "refused: the Claude Code user settings set an Anthropic key in env; a key takes precedence over the "
                "login and bills the API (REQ-F3-19)"
            ) from None


def session_environment() -> dict[str, str]:
    """The environment the sessions run in, built rather than inherited: home, user, locale and a ``PATH`` to
    ``claude`` and ``node``. Nothing of the operator's shell, so no key in it reaches a session."""
    dirs = [str(Path(found).parent) for name in ("claude", "node") if (found := shutil.which(name))]
    path = os.pathsep.join(dict.fromkeys([*dirs, *os.defpath.split(os.pathsep)]))
    return {"HOME": str(Path.home()), "USER": getpass.getuser(), "LANG": "C.UTF-8", "PATH": path}


def session_command(schema: Mapping[str, Any]) -> list[str]:
    """One fresh, tool-less print-mode session at Opus 5.5, effort xhigh, under the packet's schema."""
    return [
        "claude", "-p", "--model", MODEL, "--effort", EFFORT, "--output-format", "json",
        "--json-schema", json.dumps(schema, sort_keys=True), "--tools", "", "--no-session-persistence",
    ]  # fmt: skip


type Runner = Callable[[Sequence[str], str, Mapping[str, str]], str]


def run_session(command: Sequence[str], prompt: str, environment: Mapping[str, str]) -> str:
    """The real session: ``claude`` with the prompt on stdin (outside tests only; the operator starts the loop)."""
    try:
        done = subprocess.run(  # noqa: S603
            list(command), input=prompt, env=dict(environment), capture_output=True, text=True, check=False,
            timeout=7_200,
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise SessionFailedError(None, _text(exc.stderr) or "timed out after 7,200 s", _text(exc.stdout)) from None
    if done.returncode != 0:
        raise SessionFailedError(done.returncode, done.stderr, done.stdout)
    return done.stdout


def _text(raw: str | bytes | None) -> str:
    return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw or ""


@dataclass
class LabelRun:
    labelled: list[str]
    skipped: list[str]
    stopped: bool
    failed: list[str] = field(default_factory=list)  # sessions kept aside (``.err``), run again on the next pass
    error: str | None = None  # a session that exited non-zero: the loop stopped there (``SessionFailedError``)


def label(
    packets: Path,
    results: Path,
    *,
    marker: Path = MARKER,
    environment: Mapping[str, str] | None = None,
    runner: Runner | None = None,
    limit: int | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> LabelRun:
    """The loop: one fresh session per unfinished packet, in packet order; resumable and stoppable. A session that
    errs or answers outside the packet's schema is written to ``<packet>.err`` and is not finished; one that exits
    non-zero (``SessionFailedError``: its exit code and stderr go to ``<packet>.err``) also stops the loop, which a
    rerun resumes."""
    env = session_environment() if environment is None else dict(environment)
    session = runner or run_session
    check_marker(marker, clock)
    check_environment(env)
    if "HOME" in env:
        check_settings(Path(env["HOME"]))
    _outside_git(results).mkdir(parents=True, exist_ok=True)
    run = LabelRun([], [], stopped=False)
    for path in sorted(packets.glob("*.json")):
        packet = json.loads(path.read_text(encoding="utf-8"))
        target = results / path.name
        if target.exists():
            run.skipped.append(packet["packet_id"])
            continue
        if (results / STOP_FILE).exists() or (limit is not None and len(run.labelled) + len(run.failed) >= limit):
            run.stopped = True
            break
        result = {"packet_id": packet["packet_id"], "packet_sha256": _sha256(path), "model_requested": MODEL,
                  "effort": EFFORT, "labelled_at": clock.now().isoformat().replace("+00:00", "Z")}  # fmt: skip
        try:
            output = session(session_command(packet["json_schema"]), f"{packet['instructions']}\n\n{packet['input']}",
                             env)  # fmt: skip
        except SessionFailedError as exc:
            target.with_suffix(".err").write_text(json.dumps({**result, "error": str(exc), "exit": exc.returncode,
                                                              "stderr": exc.stderr, "output": exc.stdout}),
                                                  encoding="utf-8")  # fmt: skip
            run.failed.append(packet["packet_id"])
            run.stopped, run.error = True, str(exc)
            break
        try:
            result["session"] = json.loads(output)
            _checked(packet, result["session"])
        except (json.JSONDecodeError, LabelRefusedError) as exc:
            failed = target.with_suffix(".err")
            failed.write_text(json.dumps({**result, "error": str(exc), "output": output}), encoding="utf-8")
            run.failed.append(packet["packet_id"])
            continue
        partial = target.with_suffix(".part")
        partial.write_text(json.dumps(result, sort_keys=True), encoding="utf-8")
        partial.replace(target)  # whole or not at all
        run.labelled.append(packet["packet_id"])
    return run


# ---- import -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PacketRecord:
    """The run record of one packet (REQ-F3-09): the model the session answered with, the effort, the packet hash."""

    packet_id: str
    packet_sha256: str
    model: str
    effort: str
    labelled_at: str
    items: int  # grades, or reviews of a draft-review packet


@dataclass(frozen=True)
class ReferenceLabel:
    query_id: str
    url_key: str
    grade: int
    labeler: str  # reference:claude-opus-5.5-xhigh@<prompt>


def _structured(session: Mapping[str, Any]) -> Any:
    if session.get("is_error") or session.get("subtype") not in (None, "success"):
        raise LabelRefusedError("the session ended in an error")
    if "structured_output" in session:
        return session["structured_output"]
    result = session.get("result")
    try:
        return json.loads(result) if isinstance(result, str) else result
    except json.JSONDecodeError:
        raise LabelRefusedError("the session's result is not JSON") from None


def _answered_model(session: Mapping[str, Any]) -> str:
    models = sorted(str(name) for name in session.get("modelUsage") or {})
    if len(models) != 1:
        raise LabelRefusedError(f"the session names {len(models)} models; exactly one is recorded")
    if not _ANSWERED.fullmatch(models[0]):
        raise LabelRefusedError(f"the session answered as {models[0]}, not Claude Opus 5.5")
    return models[0]


def _checked(packet: Mapping[str, Any], session: Mapping[str, Any]) -> tuple[Any, str]:
    """The session's output, valid under the packet's schema and covering each of its items once, and its model."""
    output = _structured(session)
    try:
        jsonschema.validate(output, packet["json_schema"])
    except jsonschema.ValidationError as exc:
        raise LabelRefusedError(f"not valid under the packet's schema ({exc.message})") from None
    if packet.get("schema") == REVIEW_SCHEMA_ID:
        answered, wanted = [r["draft_id"] for r in output["reviews"]], packet["drafts"]
    else:
        answered, wanted = [g["document_id"] for g in output["grades"]], [d["document_id"] for d in packet["documents"]]
    if sorted(answered) != sorted(wanted):
        raise LabelRefusedError("every item of the packet is answered exactly once (graded exactly once)")
    return output, _answered_model(session)


def _results(packets: Path, results: Path) -> list[tuple[dict[str, Any], Any, PacketRecord]]:
    found = []
    for path in sorted(results.glob("*.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        packet_path = packets / path.name
        if not packet_path.exists() or _sha256(packet_path) != result["packet_sha256"]:
            raise LabelRefusedError(f"{path.name}: its packet is missing or changed since the session")
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        try:
            output, model = _checked(packet, result["session"])
        except LabelRefusedError as exc:
            raise LabelRefusedError(f"{path.name}: {exc}") from None
        items = len(output["reviews"] if packet.get("schema") == REVIEW_SCHEMA_ID else output["grades"])
        record = PacketRecord(packet["packet_id"], result["packet_sha256"], model, result["effort"],
                              result["labelled_at"], items)  # fmt: skip
        found.append((packet, output, record))
    return found


def import_results(packets: Path, results: Path) -> tuple[list[ReferenceLabel], list[PacketRecord]]:
    """The labels of every finished packet and the run record of each, or ``LabelRefusedError`` at the first result
    that is not schema-valid, grades a document twice or not at all, answered as another model, or whose packet
    changed since its session."""
    labels: list[ReferenceLabel] = []
    records: list[PacketRecord] = []
    for packet, output, record in _results(packets, results):
        if packet.get("schema") != PACKET_SCHEMA:
            raise LabelRefusedError(f"{packet['packet_id']}: not a reference packet")
        pairs = {d["document_id"]: (d["query_id"], d["url_key"]) for d in packet["documents"]}
        labeler = f"reference:claude-opus-5.5-{record.effort}@{packet['prompt_version']}"
        labels += [ReferenceLabel(*pairs[g["document_id"]], int(g["grade"]), labeler) for g in output["grades"]]
        records.append(record)
    return labels, records


def import_reviews(packets: Path, results: Path) -> tuple[dict[str, dict[str, Any]], list[PacketRecord]]:
    """Opus's draft reviews by draft id (for ``es_eval.drafting.kept_items``) and the run record of each packet."""
    reviews: dict[str, dict[str, Any]] = {}
    records: list[PacketRecord] = []
    for packet, output, record in _results(packets, results):
        if packet.get("schema") != REVIEW_SCHEMA_ID:
            raise LabelRefusedError(f"{packet['packet_id']}: not a draft-review packet")
        reviews.update({r["draft_id"]: dict(r) for r in output["reviews"]})
        records.append(record)
    return reviews, records


def check_retest(first: Sequence[PacketRecord], retest: Sequence[PacketRecord]) -> None:
    """A retest session runs at least a day after the last first-labelling session (§10.8 "Retest")."""
    if not first or not retest:
        raise ValueError("a retest compares two labelled runs")
    last = max(datetime.fromisoformat(r.labelled_at) for r in first)
    early = [r.packet_id for r in retest if datetime.fromisoformat(r.labelled_at) < last + timedelta(days=1)]
    if early:
        raise LabelRefusedError(f"retest packets {early} ran less than a day after the first labels")


def write_records(path: Path, records: Sequence[PacketRecord]) -> None:
    """The run record (no text): one line a packet."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(asdict(r), sort_keys=True) + "\n" for r in records), encoding="utf-8")
