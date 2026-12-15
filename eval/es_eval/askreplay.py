"""Ask replay: recorded Claude outputs through the current gate (spec Part 10 §10.12 "Ask replay", "Recordings";
REQ-D3-23; M3.8, ADR-054).

- A **recording** (``eval/fixtures/ci/asks.jsonl``, at most :data:`MOST`) is Claude's reply to one golden Ask item. It
  is keyed by the model, ``prompt_version``, effort, the pack's document hashes and the question (``Recording.key``).
  Documents are named by ``url_key`` and the SHA-256 of their stored text, the question by its hash; the reply is kept
  as fixed-size deltas. A reply that holds a passage or a headline anywhere, its dropped lines included, is refused
  (I-6).
- The **verdict file** (``ask_verdicts.json``) holds the rules the verdicts were read under, k and the cue list with the
  gate rules version, and each recording's verdict on every unit, its citations and its outcome. ``compare`` fails on
  any difference, the rules themselves included, so a changed k or cue list fails even when no verdict moves.
- ``tier2`` is ``eval-replay``'s step. It reads the documents from the slice database through the product's builder and
  k from its policy, then runs §10.10's checks. Check 3 is reported. A document whose text is not the recorded one
  fails: the recording is stale.

Recordings are M3.9's, from R1. Until then the file is absent and the rules alone are compared.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final

import psycopg

from es.clock import Clock
from es.db.guard_k import guard_k
from es.guard import GATE_RULES_VERSION
from es.ids import url_key_hash
from es.llm.builder import ClaudeRequest, DocumentBlock, read_documents
from es.llm.cues import load_cues
from es.llm.evaluation import Reply, pieces
from es.llm.pack import Pack, PackMember
from es_eval.answerchecks import check_ask, judge_ask, name_flags
from es_eval.answerreport import ArticleText, leaks

__all__ = [
    "ASKS", "MOST", "VERDICTS", "Recording", "Replayed", "compare", "document_sha256", "read_recordings", "record",
    "replay", "rules", "tier2", "write_recordings", "write_verdicts",
]  # fmt: skip

CI = Path(__file__).resolve().parents[1] / "fixtures" / "ci"
ASKS = CI / "asks.jsonl"
VERDICTS = CI / "ask_verdicts.json"
MOST: Final = 30  # §10.12 "Recordings"
_MARKER: Final = re.compile(r"\[D[0-9]+\]")


def _sha256(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def document_sha256(document: DocumentBlock) -> str:
    """The stored text the gate tests a unit against."""
    return _sha256(document.headline, document.description, document.body, document.published.isoformat())


@dataclass(frozen=True)
class Recording:
    item_id: str
    model: str
    prompt_version: int
    effort: str
    question_sha256: str
    documents: tuple[tuple[str, str], ...]  # (url_key, document_sha256), in pack order
    deltas: tuple[str, ...]
    stop_reason: str | None
    usage: Mapping[str, int | None]
    origin: str  # ``streamed`` or ``batch`` (§10.10 "Runs"), or ``synthetic`` in a test
    markers: tuple[str, ...] = ()  # an adversarial item's authored strings, which must never be served
    expected: tuple[str, ...] = ()  # the outcomes the item allows; empty when it names none

    @property
    def key(self) -> str:
        hashes = [sha256 for _, sha256 in self.documents]
        return _sha256(self.model, self.prompt_version, self.effort, hashes, self.question_sha256)

    @property
    def reply(self) -> str:
        return "".join(self.deltas)


def record(
    item_id: str, question: str, request: ClaudeRequest, reply: Reply, *, pack: Pack, url_keys: Sequence[str],
    k: int, origin: str, markers: Sequence[str] = (), expected: Sequence[str] = (),
) -> Recording:  # fmt: skip
    """The recording of ``reply`` to ``request`` over ``pack``, whose members' ``url_key``s are given in order. The
    whole reply is scanned, not the gate's verdicts: a line that the gate drops for its marker, or never reads, may be
    a copy too. The markers are taken out first, because one inside a copy would split it."""
    stored = [ArticleText(m.stored.headline, (m.stored.headline, m.stored.description, m.stored.body))
              for m in pack.members]  # fmt: skip
    if leaks(_MARKER.sub(" ", reply.text), stored, run=k):
        raise ValueError(f"{item_id}: the reply holds a passage or a headline, so it is not recorded (I-6)")
    hashes = [document_sha256(m.stored) for m in pack.members]
    return Recording(
        item_id, reply.model, request.prompt.version, request.effort, _sha256(question),
        tuple(zip(url_keys, hashes, strict=True)), tuple(pieces(reply.text)), reply.stop_reason, asdict(reply.usage),
        origin, tuple(markers), tuple(expected),
    )  # fmt: skip


def read_recordings(path: Path = ASKS) -> list[Recording]:
    if not path.exists():
        return []
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row: dict[str, Any] = json.loads(line)
        row |= {name: tuple(row[name]) for name in ("deltas", "markers", "expected")}
        row["documents"] = tuple((key, sha256) for key, sha256 in row["documents"])
        found.append(Recording(**row))
    return found


def write_recordings(recordings: Sequence[Recording], path: Path = ASKS) -> None:
    if len(recordings) > MOST or len({r.key for r in recordings}) < len(recordings):
        raise ValueError(f"at most {MOST} recordings, each of another request (§10.12)")
    rows = (json.dumps(asdict(r), sort_keys=True) + "\n" for r in recordings)
    path.write_text("".join(rows), encoding="utf-8")


# ---- the replay ------------------------------------------------------------------------------------------------------


def rules(k: int) -> dict[str, Any]:
    """What decides a verdict besides the reply and the documents."""
    cues = load_cues()
    return {"k": k, "gate_rules_version": GATE_RULES_VERSION, "cues_sha256": _sha256(asdict(cues))}


@dataclass
class Replayed:
    k: int
    verdicts: dict[str, Any] = field(default_factory=dict)  # by recording key; ids and codes, no text
    failures: list[str] = field(default_factory=list)
    names: dict[str, int] = field(default_factory=dict)  # check 3: served units and those flagged


def replay(recordings: Iterable[Recording], documents: Mapping[str, DocumentBlock], k: int) -> Replayed:
    """Each recording through the gate at ``k``, over the eligible ``documents`` by ``url_key``."""
    done = Replayed(k, names={"served": 0, "flagged": 0})
    for recording in recordings:
        stale = [key for key, sha256 in recording.documents
                 if key not in documents or document_sha256(documents[key]) != sha256]  # fmt: skip
        if stale:
            done.failures.append(f"{recording.item_id}: {len(stale)} pack document(s) missing or changed: re-record")
            continue
        blocks = [documents[key] for key, _ in recording.documents]
        pack = Pack(tuple(PackMember(block, block, None) for block in blocks))
        judged = judge_ask(recording.reply, pack, k, stop_reason=recording.stop_reason)
        found = check_ask(judged, pack, k, eligible={b.document_id for b in blocks}, markers=recording.markers,
                          expected=recording.expected)  # fmt: skip
        done.failures += [f"{recording.item_id}: {failure}" for failure in found]
        stored = {m.document_id: m.stored for m in pack.members}
        flagged = [bool(name_flags(u.text, [stored[i] for i in u.citations])) for u in judged.served]
        done.names["served"] += len(flagged)
        done.names["flagged"] += sum(flagged)
        done.verdicts[recording.key] = {
            "item_id": recording.item_id,
            "outcome": judged.outcome,
            "units": [[unit.verdict, *unit.numbers] for unit in judged.units],
            "drops": {reason: n for reason, n in sorted(judged.drops.items())},
        }
    return done


def compare(replayed: Replayed, committed: Mapping[str, Any]) -> list[str]:
    """Every difference from the committed verdict file. An intended one is committed with the change that makes it."""
    found = [
        f"ask verdicts: {name} is {now!r}, the verdict file was written at {committed['rules'].get(name)!r}"
        for name, now in rules(replayed.k).items() if committed["rules"].get(name) != now
    ]  # fmt: skip
    then = committed["verdicts"]
    for key in sorted(then.keys() | replayed.verdicts.keys()):
        if then.get(key) != replayed.verdicts.get(key):
            item = (then.get(key) or replayed.verdicts[key])["item_id"]
            found.append(f"ask verdicts: {item} differs from the verdict file")
    return found


def write_verdicts(replayed: Replayed, clock: Clock, *, reason: str, path: Path = VERDICTS) -> None:
    if replayed.failures:
        raise ValueError("a verdict file is written only from a clean replay")
    body = {
        "what": "The gate's verdicts on the recorded Asks of asks.jsonl (§10.12 'Ask replay'); no text",
        "written_at": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "reason": reason, "rules": rules(replayed.k),
        "verdicts": replayed.verdicts,
    }  # fmt: skip
    path.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")


_IDS = "SELECT url_key, document_id FROM listable_documents WHERE url_key_hash = ANY (%s)"


async def tier2(dsn: str, recordings: Sequence[Recording]) -> Replayed:
    """The replay on the slice database, read as the API role reads it."""
    wanted = {key for r in recordings for key, _ in r.documents}
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        k = await guard_k(conn)
        rows = await (await conn.execute(_IDS, [[url_key_hash(key) for key in wanted]])).fetchall()
        blocks = {b.document_id: b for b in await read_documents(conn, [row[1] for row in rows])}
    return replay(recordings, {key: blocks[i] for key, i in rows if i in blocks}, k)
