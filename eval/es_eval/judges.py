"""Judge, labeler and drafter clients (spec Part 10 §10.8 "Roles", §10.10 "Reference labels", §10.14, §10.15;
REQ-D3-07, REQ-D3-12, REQ-D3-26, REQ-F3-16; M1.8a). Importable only under ``eval/`` (§11.3's import rows).

:func:`open_session` is the one way to a client, and it runs the guards in this order before any client exists:

1. the vendor record passes the role's vendor and model (:func:`es_eval.vendors.require_pass`);
2. a calibrated role's fingerprint has a passing calibration (:func:`es_eval.fingerprint.require_calibrated`), unless
   the session is the calibration itself;
3. the run's worst case, every planned call at its maximum tokens, is admitted by M0.9's stop rule
   (:func:`es_eval.spend.authorize`);
4. only then is ``connect`` called to build the transport.

Every request carries a strict JSON schema and the role's effort (``low`` for the judges and the drafter; the
faithfulness judge may be tried at ``medium``; the labelers at the highest level each accepts). OpenAI requests carry
``store: false``; a Batch's input, output and error files are deleted after download, and a Batch whose files cannot
all be deleted fails the run. Each call records the requested and returned model strings, the prompt version, the
tokens and the latency, appends its ledger row, and is checked against the calibrated model string. A session makes at
most the calls it planned, each capped at the planned output tokens, so the estimate stays a worst case. Sessions take
only audited payloads (:mod:`es_eval.audit`).

The real transports wrap the vendors' SDKs, imported when a real transport is built, never in ``ES_MODE=test`` or
``drill`` (the product's real-client rule); each is handed its key from :func:`es_eval.keys.eval_key`. Tests use
:mod:`es_eval.fakes`.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from es.clock import SYSTEM_CLOCK, Clock
from es.config.settings import Settings
from es.vendors.factory import require_real_client
from es_eval import spend
from es_eval.audit import AuditedPayload, Purpose
from es_eval.fingerprint import (
    CalibrationBook,
    CalibrationRecord,
    JudgeKey,
    Prompt,
    check_returned,
    require_calibrated,
)
from es_eval.keys import eval_key
from es_eval.vendors import load_record, require_pass

__all__ = [
    "ROLES",
    "BatchDeletionError",
    "BatchFailedError",
    "GeminiTransport",
    "JudgeCall",
    "JudgeSession",
    "OpenAITransport",
    "Role",
    "gemini_transport",
    "open_session",
    "openai_transport",
    "require_strict",
]


@dataclass(frozen=True)
class Role:
    name: str
    provider: str
    model: str
    efforts: tuple[str, ...]  # the first is the default
    purpose: Purpose
    # Labels count only with a passing calibration record of the fingerprint: the judges' (§10.8) and the labelers',
    # whose model-string change re-runs calibration too (§10.14 "Re-run triggers"; their record is M3.8's competence
    # check). The drafter's drafts are reviewed, not counted.
    calibrated: bool


# §10.8 "Roles" and §10.10: Luna judges relevance and drafts; Terra judges faithfulness; Sol and Carbon label answers.
ROLES: Mapping[str, Role] = {
    role.name: role
    for role in (
        Role("relevance", "openai", "gpt-6-luna", ("low",), Purpose.RELEVANCE, calibrated=True),
        Role("drafting", "openai", "gpt-6-luna", ("low",), Purpose.DRAFTING, calibrated=False),
        Role("faithfulness", "openai", "gpt-6.1-terra", ("low", "medium"), Purpose.FAITHFULNESS, calibrated=True),
        Role("label-sol", "openai", "gpt-6.2-sol", ("xhigh",), Purpose.ANSWER_LABEL, calibrated=True),
        Role("label-carbon", "google", "gemini-4-carbon", ("xhigh",), Purpose.ANSWER_LABEL, calibrated=True),
    )
}


class BatchFailedError(RuntimeError):
    """A Batch that did not complete (its files are deleted all the same)."""


class BatchDeletionError(RuntimeError):
    """A Batch file that could not be deleted: the run fails (§10.8)."""


def require_strict(schema: Mapping[str, Any], where: str = "$") -> None:
    """Refuse a schema that is not strict: every object closes its properties and requires all of them."""
    if schema.get("type") == "object" or "properties" in schema:
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is not False:
            raise ValueError(f"{where}: a strict schema sets additionalProperties false")
        if set(schema.get("required", ())) != set(properties):
            raise ValueError(f"{where}: a strict schema requires every property")
        for name, child in properties.items():
            require_strict(child, f"{where}.{name}")
    if isinstance(schema.get("items"), Mapping):
        require_strict(schema["items"], f"{where}[]")
    for key in ("anyOf", "$defs"):
        children = schema.get(key)
        for name, child in children.items() if isinstance(children, Mapping) else enumerate(children or ()):
            require_strict(child, f"{where}.{key}.{name}")


class OpenAITransport(Protocol):
    def create_response(self, body: Mapping[str, Any]) -> dict[str, Any]: ...
    def upload_batch_input(self, content: bytes) -> str: ...
    def create_batch(self, input_file_id: str) -> str: ...
    def batch_status(self, batch_id: str) -> dict[str, Any]: ...
    def download(self, file_id: str) -> bytes: ...
    def delete_file(self, file_id: str) -> None: ...
    def cancel_batch(self, batch_id: str) -> None: ...


class GeminiTransport(Protocol):
    def generate(self, model: str, request: Mapping[str, Any]) -> dict[str, Any]: ...
    def batch_generate(self, model: str, requests: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class JudgeCall:
    custom_id: str
    output: Any  # the parsed structured output
    model_requested: str
    model_returned: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    latency_s: float
    batch: bool


@dataclass
class JudgeSession:
    """One role's calls in one run. Made by :func:`open_session`, never directly."""

    run_id: str
    role: Role
    effort: str
    prompt: Prompt
    schema_name: str
    schema: Mapping[str, Any]
    plan: spend.PlannedCall  # the session's calls: count, Batch or not, token caps (one line, one model)
    prices: Mapping[tuple[str, str], spend.Price]
    ledger: spend.SpendLedger
    book: CalibrationBook
    calibration: CalibrationRecord | None
    transport: Any
    watermark: int | None = None  # the run's pinned watermark: a payload read at another is refused
    clock: Clock = SYSTEM_CLOCK
    wait: Callable[[float], None] = time.sleep
    poll_s: float = 60.0
    calls: list[JudgeCall] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    rows: list[spend.LedgerRow] = field(default_factory=list)
    _sent: int = 0
    _overrun: bool = False

    # -- requests

    def request(self, payload: AuditedPayload) -> dict[str, Any]:
        """The request body for ``payload`` (what the fakes snapshot)."""
        if not payload.sealed or payload.purpose is not self.role.purpose or payload.prompt != self.prompt:
            raise ValueError(f"{self.role.name} sends only payloads audited for {self.role.purpose} with its prompt")
        if self.watermark is not None and payload.watermark not in (None, self.watermark):
            raise ValueError(f"a payload read at watermark {payload.watermark}, not the run's {self.watermark}")
        cap = self.plan.max_output_tokens
        if self.role.provider == "openai":
            return {
                "model": self.role.model, "store": False, "reasoning": {"effort": self.effort},
                "instructions": self.prompt.text, "input": payload.text, "max_output_tokens": cap,
                "text": {"format": {"type": "json_schema", "name": self.schema_name, "schema": dict(self.schema),
                                    "strict": True}},
            }  # fmt: skip
        return {
            "contents": [{"role": "user", "parts": [{"text": payload.text}]}],
            "config": {
                "system_instruction": self.prompt.text, "response_mime_type": "application/json",
                "response_json_schema": dict(self.schema), "max_output_tokens": cap,
                "thinking_config": {"thinking_level": self.effort.upper()},
            },
        }  # fmt: skip

    def _reserve(self, count: int, *, batch: bool) -> None:
        """Refuse a call the plan did not price: past its count, in the other mode (a Batch plan is half price),
        or after a call ran past the plan's token caps."""
        if batch is not self.plan.batch:
            raise spend.SpendRefusedError(f"{self.role.name}: planned {'as' if self.plan.batch else 'without'} Batch")
        if self._overrun:
            raise spend.SpendRefusedError(f"{self.role.name}: a call ran past the planned tokens; the run stops")
        if self._sent + count > self.plan.count:
            raise spend.SpendRefusedError(f"{self.role.name}: {self._sent + count} calls, {self.plan.count} planned")
        self._sent += count

    # -- one call, and a batch

    def judge(self, payload: AuditedPayload) -> JudgeCall | None:
        """One synchronous call; None when it failed (its row is ledgered all the same, its id is in ``failed``)."""
        body = self.request(payload)
        self._reserve(1, batch=False)
        custom_id = f"{self.run_id}-{self._sent}"
        started = time.monotonic()
        if self.role.provider == "openai":
            answer = self.transport.create_response(body)
        else:
            answer = self.transport.generate(self.role.model, body)
        settled = [self._settle(custom_id, answer, time.monotonic() - started, batch=False)]
        checked = self._checked(settled)
        return checked[0] if checked else None

    def judge_batch(self, payloads: Sequence[AuditedPayload]) -> list[JudgeCall]:
        bodies = [self.request(payload) for payload in payloads]
        self._reserve(len(bodies), batch=True)
        ids = [f"{self.run_id}-{self._sent - len(bodies) + n + 1}" for n in range(len(bodies))]
        started = time.monotonic()
        if self.role.provider == "google":
            answers = self.transport.batch_generate(self.role.model, bodies)
            elapsed = time.monotonic() - started
            return self._checked([self._settle(i, a, elapsed, batch=True) for i, a in zip(ids, answers, strict=True)])
        return self._openai_batch(ids, bodies, started)

    def _openai_batch(self, ids: list[str], bodies: list[dict[str, Any]], started: float) -> list[JudgeCall]:
        lines = [json.dumps({"custom_id": i, "method": "POST", "url": "/v1/responses", "body": b}) for i, b in
                 zip(ids, bodies, strict=True)]  # fmt: skip
        files = [self.transport.upload_batch_input(("\n".join(lines) + "\n").encode("utf-8"))]
        try:
            batch_id = self.transport.create_batch(files[0])
            status = self._poll(batch_id)
            files += [status[k] for k in ("output_file_id", "error_file_id") if status.get(k)]
            elapsed = time.monotonic() - started
            settled: list[JudgeCall | None] = []
            if status.get("output_file_id"):  # an expired or cancelled Batch bills what it finished: ledger it
                for raw in self.transport.download(status["output_file_id"]).decode("utf-8").splitlines():
                    line = json.loads(raw)
                    response = line.get("response") or {}
                    answer = response.get("body") if response.get("status_code") == 200 else None
                    settled.append(self._settle(line["custom_id"], answer, elapsed, batch=True))
            answered = {c.custom_id for c in settled if c is not None} | set(self.failed)
            self.failed += [i for i in ids if i not in answered]
            if status.get("status") != "completed":
                raise BatchFailedError(f"{self.role.name}: batch {batch_id} ended {status.get('status')}")
            return self._checked(settled)
        finally:
            self._delete(files)

    def _poll(self, batch_id: str) -> dict[str, Any]:
        """The Batch's terminal status. A failure while waiting cancels the Batch and names it, since its output
        files are not known yet and must then be deleted at the vendor by hand."""
        try:
            status: dict[str, Any] = self.transport.batch_status(batch_id)
            while status.get("status") in ("validating", "in_progress", "finalizing", "cancelling"):
                self.wait(self.poll_s)
                status = self.transport.batch_status(batch_id)
        except Exception as exc:
            with contextlib.suppress(Exception):
                self.transport.cancel_batch(batch_id)
            raise BatchFailedError(
                f"{self.role.name}: batch {batch_id} lost while waiting ({type(exc).__name__}); its cancellation was "
                "requested: delete its output and error files at the vendor"
            ) from exc
        return status

    def _delete(self, files: list[str]) -> None:
        undeleted = []
        for file_id in files:
            try:
                self.transport.delete_file(file_id)
            except Exception:
                undeleted.append(file_id)
        if undeleted:
            raise BatchDeletionError(f"{self.role.name}: {len(undeleted)} Batch file(s) not deleted; the run fails")

    # -- settling: the ledger row, the parse, the caps, the model check

    def _read(self, answer: Mapping[str, Any]) -> tuple[str, int, int, str, bool]:
        """(returned model string, input tokens, output tokens, output text, complete) of one answer."""
        if self.role.provider == "openai":
            usage = answer.get("usage") or {}
            text = "".join(c.get("text", "") for item in answer.get("output") or [] if item.get("type") == "message"
                           for c in item.get("content") or [] if c.get("type") == "output_text")  # fmt: skip
            complete = answer.get("status") in (None, "completed")
            return (str(answer.get("model") or ""), int(usage.get("input_tokens") or 0),
                    int(usage.get("output_tokens") or 0), text, complete)  # fmt: skip
        usage = answer.get("usage_metadata") or {}
        candidate = (answer.get("candidates") or [{}])[0] or {}
        text = "".join(p.get("text") or "" for p in (candidate.get("content") or {}).get("parts") or [])
        complete = candidate.get("finish_reason") in (None, "STOP")
        tokens_out = int(usage.get("candidates_token_count") or 0) + int(usage.get("thoughts_token_count") or 0)
        return (
            str(answer.get("model_version") or ""),
            int(usage.get("prompt_token_count") or 0),
            tokens_out,
            text,
            complete,
        )

    def _settle(
        self, custom_id: str, answer: Mapping[str, Any] | None, elapsed: float, *, batch: bool
    ) -> JudgeCall | None:
        """Ledger a paid answer, then parse it; an answer that is cut off, refused, unparseable or that names no
        model is a failed call (its row stands). A vendor error with no answer is failed and unbilled."""
        if answer is None or answer.get("error"):
            self.failed.append(custom_id)
            return None
        returned, tokens_in, tokens_out, text, complete = self._read(answer)
        self.rows.append(self.ledger.record(
            self.prices, self.clock, run_id=self.run_id, line=self.plan.line, provider=self.role.provider,
            model_requested=self.role.model, model_returned=returned, prompt_version=self.prompt.version,
            input_tokens=tokens_in, output_tokens=tokens_out, batch=batch,
        ))  # fmt: skip
        if tokens_in > self.plan.max_input_tokens or tokens_out > self.plan.max_output_tokens:
            self._overrun = True
        try:
            output = json.loads(text) if complete and text and returned else None
        except ValueError:
            output = None
        if output is None:
            self.failed.append(custom_id)
            return None
        call = JudgeCall(custom_id, output, self.role.model, returned, self.prompt.version, tokens_in, tokens_out,
                         elapsed, batch)  # fmt: skip
        self.calls.append(call)
        return call

    def _checked(self, settled: Sequence[JudgeCall | None]) -> list[JudgeCall]:
        """The settled calls (rows already written), after the calibrated model string and the token caps."""
        calls = [call for call in settled if call is not None]
        for call in calls:
            if self.calibration is not None:
                check_returned(self.book, self.calibration, call.model_returned, self.clock, self.run_id)
        if self._overrun:
            raise spend.SpendRefusedError(f"{self.role.name}: a call ran past the planned tokens; the run stops")
        return calls

    def report(self) -> dict[str, Any]:
        """What a run report carries of this judge: the fingerprint, the model strings, tokens and costs."""
        return {
            "role": self.role.name, "provider": self.role.provider, "model_requested": self.role.model,
            "model_returned": sorted({c.model_returned for c in self.calls}), "prompt_version": self.prompt.version,
            "prompt_sha256": self.prompt.sha256, "effort": self.effort, "calls": len(self.calls),
            "failed": len(self.failed), "input_tokens": sum(r.input_tokens for r in self.rows),
            "output_tokens": sum(r.output_tokens for r in self.rows),
            "usd": str(sum((Decimal(r.usd) for r in self.rows), Decimal(0))),
        }  # fmt: skip


def open_session(
    *,
    run_id: str,
    role: str,
    prompt: Prompt,
    schema_name: str,
    schema: Mapping[str, Any],
    plan: spend.PlannedCall,
    connect: Callable[[], Any],
    effort: str | None = None,
    watermark: int | None = None,
    calibrating: bool = False,
    hold_reserve: bool = True,
    record: Mapping[str, Any] | None = None,
    book: CalibrationBook | None = None,
    ledger: spend.SpendLedger | None = None,
    prices: Mapping[tuple[str, str], spend.Price] | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> JudgeSession:
    """Run the guards in order (vendor pass, calibration, the stop rule), then build the transport. ``plan`` is the
    session's one class of calls: this role's model, at most ``count`` calls, Batch or not, at its token caps."""
    the_role = ROLES[role]
    effort = effort or the_role.efforts[0]
    if effort not in the_role.efforts:
        raise ValueError(f"{role} runs at {', '.join(the_role.efforts)}, not {effort}")
    require_strict(schema)
    if (plan.provider, plan.model) != (the_role.provider, the_role.model) or plan.count < 1:
        raise ValueError(f"the plan lists this session's calls, all to {the_role.provider}/{the_role.model}")
    require_pass(load_record() if record is None else record, the_role.provider, the_role.model)
    book = book or CalibrationBook()
    calibration = None
    if the_role.calibrated and not calibrating:
        calibration = require_calibrated(book, JudgeKey.of(the_role.name, the_role.model, prompt, effort))
    prices = spend.read_prices() if prices is None else prices
    ledger = ledger or spend.SpendLedger()
    spend.authorize([plan], prices, ledger, hold_reserve=hold_reserve)
    return JudgeSession(
        run_id, the_role, effort, prompt, schema_name, schema, plan, prices, ledger, book, calibration, connect(),
        watermark, clock,
    )  # fmt: skip


# --------------------------------------------------------------------------------------------------------------
# The real transports: the vendors' SDKs, built only outside tests, with the evaluation key.

OPENAI_BASE_URL = "https://api.openai.com/v1"


def _refuse_in_tests(service: str, mode_source: Mapping[str, str] | None) -> None:
    """The product's real-client rule (spec §11.4.5): no real client in ``ES_MODE=test`` or ``drill``. It reads the
    mode itself, so nothing under ``eval/`` reads the environment; evaluation keys are not secret files, so none is
    named."""
    require_real_client(
        Settings(database_url=""), service=f"evaluation {service}", secret_file=None, environ=mode_source
    )


class _SdkOpenAI:  # pragma: no cover -- never built in tests
    def __init__(self, client: Any) -> None:
        self._client = client

    def create_response(self, body: Mapping[str, Any]) -> dict[str, Any]:
        return dict(self._client.responses.create(**body).model_dump())

    def upload_batch_input(self, content: bytes) -> str:
        return str(self._client.files.create(file=("batch.jsonl", content), purpose="batch").id)

    def create_batch(self, input_file_id: str) -> str:
        batch = self._client.batches.create(input_file_id=input_file_id, endpoint="/v1/responses",
                                            completion_window="24h")  # fmt: skip
        return str(batch.id)

    def batch_status(self, batch_id: str) -> dict[str, Any]:
        return dict(self._client.batches.retrieve(batch_id).model_dump())

    def download(self, file_id: str) -> bytes:
        return bytes(self._client.files.content(file_id).read())

    def delete_file(self, file_id: str) -> None:
        if not self._client.files.delete(file_id).deleted:
            raise BatchDeletionError(f"file {file_id} not deleted")

    def cancel_batch(self, batch_id: str) -> None:
        self._client.batches.cancel(batch_id)


_GEMINI_WAITING = frozenset({"JOB_STATE_PENDING", "JOB_STATE_QUEUED", "JOB_STATE_RUNNING", "JOB_STATE_CANCELLING",
                             "JOB_STATE_PAUSED", "JOB_STATE_UPDATING"})  # fmt: skip
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/"


class _SdkGemini:  # pragma: no cover -- never built in tests
    def __init__(self, client: Any, wait: Callable[[float], None] = time.sleep, poll_s: float = 60.0) -> None:
        self._client, self._wait, self._poll_s = client, wait, poll_s

    def generate(self, model: str, request: Mapping[str, Any]) -> dict[str, Any]:
        answer = self._client.models.generate_content(model=model, contents=request["contents"],
                                                      config=request["config"])  # fmt: skip
        return dict(answer.model_dump())

    def batch_generate(self, model: str, requests: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        job = self._client.batches.create(model=model, src=[dict(r) for r in requests])
        while str(job.state).rsplit(".", 1)[-1] in _GEMINI_WAITING:
            self._wait(self._poll_s)
            job = self._client.batches.get(name=job.name)
        if str(job.state).rsplit(".", 1)[-1] not in ("JOB_STATE_SUCCEEDED", "JOB_STATE_PARTIALLY_SUCCEEDED"):
            raise BatchFailedError(f"gemini batch {job.name} ended {job.state}")
        return [{"error": str(r.error)} if r.error else r.response.model_dump() for r in job.dest.inlined_responses]


def openai_transport(
    environment: Mapping[str, str], *, mode_source: Mapping[str, str] | None = None
) -> OpenAITransport:
    """The real OpenAI transport, keyed from the operator's evaluation environment file, pinned to the API host."""
    _refuse_in_tests("openai", mode_source)
    key = eval_key("openai", environment)
    sdk = importlib.import_module("openai")  # pragma: no cover
    client = sdk.OpenAI(api_key=key, base_url=OPENAI_BASE_URL)  # pragma: no cover
    # The SDK fills organization and project from OPENAI_ORG_ID and OPENAI_PROJECT_ID when not given; evaluation sends
    # neither header, so no product organization or project is billed (es_eval.keys: never an SDK default variable).
    client.organization = client.project = None  # pragma: no cover
    return _SdkOpenAI(client)  # pragma: no cover


def gemini_transport(
    environment: Mapping[str, str], *, mode_source: Mapping[str, str] | None = None
) -> GeminiTransport:
    """The real Gemini transport (the Gemini API, never Vertex), keyed from the operator's evaluation file."""
    _refuse_in_tests("google", mode_source)
    key = eval_key("google", environment)
    genai = importlib.import_module("google.genai")  # pragma: no cover
    # Pinned to the Gemini API: never Vertex, and not GOOGLE_GEMINI_BASE_URL's host.
    client = genai.Client(api_key=key, vertexai=False, http_options={"base_url": GEMINI_BASE_URL})  # pragma: no cover
    return _SdkGemini(client)  # pragma: no cover
