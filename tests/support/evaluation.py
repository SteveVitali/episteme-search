"""What the answer-evaluation tests share (M3.8): synthetic answers, sealed document views without a database, and a
labeler or judge that answers as a test tells it, on ``FakeOpenAI``. Synthetic text only (I-6)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from es_eval import audit, judges, labels, spend, vendors
from es_eval.audit import DocumentView
from es_eval.fakes import FakeOpenAI
from es_eval.fingerprint import CalibrationBook
from es_eval.labels import Answer, Label, Sentence

from es.clock import FakeClock
from tests.support.eval_record import write_passing_record

__all__ = ["CLOCK", "answer", "label", "labeled", "session", "view", "views"]

CLOCK = FakeClock(datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
_ITEM = re.compile(r"^\[item ([0-9a-f]+)\]$", re.MULTILINE)
_SENTENCE = re.compile(r"^(\d+)\. .* \[cites: ([^\]]*)\]$", re.MULTILINE)


def view(n: int, body: str = "The harbor ferry resumes on Monday.") -> DocumentView:
    """A view as ``audit.read_documents`` seals it."""
    made = DocumentView(UUID(int=n), False, "Example Gazette", CLOCK.now(), f"Headline {n}", None, body, 7, "")
    return replace(made, digest=audit._view_digest(made), _seal=audit._SEAL)


def views(*numbers: int) -> dict[UUID, DocumentView]:
    return {UUID(int=n): view(n) for n in numbers}


def answer(item_id: str, *sentences: tuple[str, tuple[int, ...]], summary: bool = False) -> Answer:
    said = tuple(Sentence(text, tuple(UUID(int=n) for n in cited)) for text, cited in sentences)
    return Answer(item_id, f"What about {len(sentences)} piers?", said, summary)


def label(name: str, *citations: bool, person: bool = False) -> Label:
    return Label(name, citations or (name not in labels.BAD,), person)


def labeled(verdict: Callable[[str, int], tuple[str, bool]]) -> Callable[[Mapping[str, Any]], Any]:
    """A model's reply to a label request: ``verdict(sentence, n)`` is the label and ``names_person``."""

    def reply(body: Mapping[str, Any]) -> Any:
        text = json.dumps(body, ensure_ascii=False).replace("\\n", "\n")
        rows = []
        for found in _SENTENCE.finditer(text):
            name, person = verdict(found.group(0), int(found.group(1)))
            cited = [{"document_id": i, "supports": name not in labels.BAD} for i in found.group(2).split(", ")]
            rows.append({"n": int(found.group(1)), "label": name, "names_person": person, "citations": cited})
        return {"sentences": rows, "completeness": 2}

    return reply


def session(directory: Path, role: str, fake: FakeOpenAI, *, run_id: str = "run-1", line: str = "11",
            calibrating: bool = True, count: int = 40) -> judges.JudgeSession:  # fmt: skip
    """``role``'s session on ``fake``, its ledger and book in ``directory``."""
    record = write_passing_record(directory)
    the_role = judges.ROLES[role]
    return judges.open_session(
        run_id=run_id, role=role, prompt=labels.prompt_of(role), schema_name="answer_labels",
        schema=labels.ANSWER_SCHEMA, connect=lambda: fake, calibrating=calibrating,
        plan=spend.PlannedCall(line, "openai", the_role.model, 5_500, 100, count=count, batch=True),
        record=vendors.load_record(record), prices=spend.read_prices(record), clock=CLOCK,
        book=CalibrationBook(directory / "calibration.jsonl"), ledger=spend.SpendLedger(directory / "ledger.jsonl"),
    )  # fmt: skip
