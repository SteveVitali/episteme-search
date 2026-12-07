"""Judge fingerprints and the calibration book (spec Part 10 §10.8 "Change of judge"; REQ-D3-12; M1.8a).

A judge is fingerprinted by its role, the model it asks for, the model string the vendor returns, the prompt version
and the SHA-256 of the prompt's text, and the effort. The digest is there so that a prompt whose text changed under an
unchanged version is a changed prompt too. ``eval/calibration.jsonl`` is the append-only book of calibration
outcomes: M1.8b's calibration tools append ``pass`` or ``fail`` with the figures that decided it; a run that sees a
returned model string other than the calibrated one appends ``invalidated``. The latest record of a fingerprint
decides.

:func:`require_calibrated` refuses a run whose judge has no passing record for its role, requested model, prompt and
effort: a changed prompt (version or text) or effort finds no record, and an ``invalidated`` record is not a pass. It
returns the record, whose ``model_returned`` every call of the run must then answer with (:func:`check_returned`):
a call that answers with another string invalidates the record and stops the run, so the next run is refused until
calibration re-runs on the stored reference labels. The book holds figures and identifiers only, never text.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from es.clock import Clock

__all__ = [
    "CALIBRATION_FILE",
    "CalibrationBook",
    "CalibrationRecord",
    "CalibrationRefusedError",
    "JudgeChangedError",
    "JudgeKey",
    "Prompt",
    "check_returned",
    "require_calibrated",
]

CALIBRATION_FILE = Path(__file__).resolve().parents[1] / "calibration.jsonl"
VERDICTS = ("pass", "fail", "invalidated")


class CalibrationRefusedError(RuntimeError):
    """A run whose judge fingerprint has no passing calibration (§10.8)."""


class JudgeChangedError(RuntimeError):
    """A call answered with a model string other than the calibrated one: the record is invalidated, the run stops."""


@dataclass(frozen=True)
class Prompt:
    """An authored prompt: its version (``rel-1``, ``faith-1`` …) and its text."""

    version: str
    text: str

    def __post_init__(self) -> None:
        if not self.version.strip() or not self.text.strip():
            raise ValueError("a prompt has a version and a text")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class JudgeKey:
    """What a run knows of its judge before the first call: everything but the returned model string."""

    role: str
    model_requested: str
    prompt_version: str
    prompt_sha256: str
    effort: str

    @classmethod
    def of(cls, role: str, model: str, prompt: Prompt, effort: str) -> JudgeKey:
        return cls(role, model, prompt.version, prompt.sha256, effort)


@dataclass(frozen=True)
class CalibrationRecord:
    role: str
    model_requested: str
    model_returned: str
    prompt_version: str
    prompt_sha256: str
    effort: str
    verdict: str  # pass | fail | invalidated
    run_id: str
    at: str  # UTC instant, from the clock
    figures: Mapping[str, Any] = field(default_factory=dict)  # the figures that decided it, or why it was invalidated

    @property
    def key(self) -> JudgeKey:
        return JudgeKey(self.role, self.model_requested, self.prompt_version, self.prompt_sha256, self.effort)


class CalibrationBook:
    """``eval/calibration.jsonl``: append-only, one row per calibration outcome."""

    def __init__(self, path: Path = CALIBRATION_FILE) -> None:
        self.path = path

    def records(self) -> list[CalibrationRecord]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [CalibrationRecord(**json.loads(line)) for line in lines if line.strip()]

    def latest(self, key: JudgeKey) -> CalibrationRecord | None:
        found = [record for record in self.records() if record.key == key]
        return found[-1] if found else None

    def append(
        self,
        clock: Clock,
        key: JudgeKey,
        *,
        model_returned: str,
        verdict: str,
        run_id: str,
        figures: Mapping[str, Any] | None = None,
    ) -> CalibrationRecord:
        if verdict not in VERDICTS:
            raise ValueError(f"a calibration verdict is one of {', '.join(VERDICTS)}")
        if not model_returned or not run_id:
            raise ValueError("a calibration record names the returned model string and its run")
        at = clock.now().isoformat().replace("+00:00", "Z")
        record = CalibrationRecord(
            key.role, key.model_requested, model_returned, key.prompt_version, key.prompt_sha256, key.effort,
            verdict, run_id, at, dict(figures or {}),
        )  # fmt: skip
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(record), sort_keys=True) + "\n")
        return record


def require_calibrated(book: CalibrationBook, key: JudgeKey) -> CalibrationRecord:
    """The passing record of ``key``, or ``CalibrationRefusedError``."""
    record = book.latest(key)
    if record is None or record.verdict != "pass":
        state = "no calibration record" if record is None else f"its latest calibration is {record.verdict}"
        raise CalibrationRefusedError(
            f"refused: judge {key.role} ({key.model_requested}, prompt {key.prompt_version} "
            f"sha256 {key.prompt_sha256[:12]}, effort {key.effort}) has {state}; re-run calibration (§10.8)"
        )
    return record


def check_returned(book: CalibrationBook, record: CalibrationRecord, returned: str, clock: Clock, run_id: str) -> None:
    """Stop the run (``JudgeChangedError``) when a call answered with a model string other than the calibrated one,
    after appending the ``invalidated`` record that refuses the next run until calibration re-runs."""
    if returned == record.model_returned:
        return
    book.append(
        clock, record.key, model_returned=record.model_returned, verdict="invalidated", run_id=run_id,
        figures={"returned": returned},
    )  # fmt: skip
    raise JudgeChangedError(
        f"judge {record.role} answered as {returned!r}, calibrated as {record.model_returned!r}: the calibration is "
        "invalidated; re-run it on the stored reference labels (§10.8)"
    )
