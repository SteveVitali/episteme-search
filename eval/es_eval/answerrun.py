"""Running the product for an answer evaluation (spec Part 10 §10.10 "Runs", "An evaluation run, in order", §10.14 "The
rule", "Cut order"; REQ-F3-14, REQ-F3-18; I-3; M3.8, ADR-054).

- :class:`RunConfig` is ``run.json``: what a run pins before it starts. It refuses a labeler that is also the judge.
- ``admit`` holds a run against the stop rule. When its estimate is too high it applies §10.14's cuts in their order:
  line C, line B, a smaller perturbation check (line 12), the held reserve. The reserve is given up only when the
  caller says that the operator allowed it.
- ``connect`` is the one way from ``eval/`` to Claude: evaluation's own key, an S1 evaluation database and an admitted
  run, then ``es.llm.evaluation``, whose reservations are rows of that database. The client spends at most what the
  plan's Claude calls of its kind, streamed or by Batch, were admitted at.
- ``run_turns`` runs product turns in process. A streamed client answers each at once. A Batch client holds each
  request; the turns run again after the Batch and find their replies. ``services``, ``ask_turn`` and ``summary_turn``
  are the product's entry points over the evaluation database.
- ``ledger_rows`` writes one ledger row for each call Claude billed, at what its usage costs.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Awaitable, Callable, Mapping, MutableMapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, cast
from uuid import UUID

import psycopg

from es.api.envelope import Notices
from es.api.problems import ProblemError
from es.api.services import ApiServices
from es.clock import Clock
from es.config.llm import Route, load_llm
from es.ids import derived_uuid7
from es.llm.ask import AskTurn, answer
from es.llm.builder import route_input_cap
from es.llm.evaluation import HELD, EvaluationClaude, Reply, SentCall, Submitted, evaluation_claude
from es.llm.spend import Usage
from es.llm.summarize import Refused, Summarized, summarize
from es.llm.system_prompt import system_prompt
from es.search.budget import SpendLedger as VoyageLedger
from es.search.pipeline import SearchPipeline, SearchRequest
from es.search.query_embedding import Caller
from es_eval import spend
from es_eval.gsm import _Connections
from es_eval.keys import eval_key
from es_eval.labels import JUDGE, LABELERS, outside_git, require_separate
from es_eval.s1 import evaluation_w

__all__ = [
    "Admitted",
    "RunConfig",
    "Turns",
    "Unmetered",
    "admit",
    "ask_turn",
    "claude_plan",
    "connect",
    "ledger_rows",
    "read_replies",
    "read_sent",
    "run_turns",
    "services",
    "summary_turn",
    "write_replies",
    "write_sent",
]  # fmt: skip

PERTURBATION_LINE: Final = "12"
SMALLER_CHECK: Final = 2  # the smaller perturbation check is one half: 20 perturbations, 18 to be caught
_CAP_MICRO: Final = int(spend.CAP_USD * 1_000_000)
_ACCOUNT: Final = UUID(int=0xE5E7A1)  # the evaluation's caller: no account row, no quota


# ---- the pinned configuration ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunConfig:
    """§10.10's ``run.json``. ``judges`` are fingerprints: role, model, prompt version and digest, effort."""

    run_id: str
    snapshot: str
    watermark: int
    commit: str
    prompt_version: int
    effort: str
    k: int
    pack_budget: int
    rerank_window: int
    recency: Mapping[str, float]
    judges: Mapping[str, Mapping[str, str]]
    judge: str = JUDGE
    labelers: tuple[str, ...] = LABELERS
    rerank_enabled: bool | None = None  # R6 pins the shipped flag; the earlier runs' pins did not name it

    def __post_init__(self) -> None:
        require_separate(self.judge, self.labelers)

    def write(self, path: Path) -> None:
        """Written once: a run whose pins changed is another run."""
        pins = {k: v for k, v in asdict(self).items() if not (k == "rerank_enabled" and v is None)}
        body = json.dumps(pins, indent=1, sort_keys=True) + "\n"
        if path.exists() and path.read_text(encoding="utf-8") != body:
            raise ValueError(f"{path.name} pins another configuration: start a new run")
        path.write_text(body, encoding="utf-8")


# ---- the estimate and the cut order ---------------------------------------------------------------------------------


def claude_plan(
    line: str, route: Route, count: int, *, batch: bool, prompt_version: int | None = None
) -> spend.PlannedCall:
    """``count`` calls of ``route`` at their worst: the input cap, its system prompt (``prompt_version``, by default
    the shipped one) written to the cache, all output tokens. A summary that fails the gate is generated twice, so its
    worst case is two calls."""
    settings = load_llm()
    prompt = system_prompt() if prompt_version is None else system_prompt(prompt_version)
    write = math.ceil(prompt.tokens * Decimal("0.25"))  # a cache write costs a quarter more than an input token
    return spend.PlannedCall(
        line, "anthropic", settings.model, route_input_cap(route, prompt) + write, settings.routes[route].max_tokens,
        count * (2 if route == "summary" else 1), batch,
    )  # fmt: skip


@dataclass(frozen=True)
class Admitted:
    plan: tuple[spend.PlannedCall, ...]
    cuts: tuple[str, ...]  # of ``spend.CUT_ORDER``, as applied
    figures: Mapping[str, Any]


def admit(
    plan: Sequence[spend.PlannedCall], prices: Mapping[tuple[str, str], spend.Price], ledger: spend.SpendLedger, *,
    may_use_reserve: bool = False,
) -> Admitted:  # fmt: skip
    """The plan that fits the stop rule, after as few of §10.14's cuts as it takes; ``SpendRefusedError`` when none is
    left. A cut that takes nothing from this plan is passed over."""
    left, cuts, hold = tuple(plan), list[str](), True
    for cut in (None, *spend.CUT_ORDER):
        if cut == "reserve":
            if not may_use_reserve:
                break
            hold = False
        elif cut is not None:
            smaller = _without(left, cut)
            if smaller == left:
                continue
            left = smaller
        if cut is not None:
            cuts.append(cut)
        try:
            return Admitted(left, tuple(cuts), spend.authorize(left, prices, ledger, hold_reserve=hold))
        except spend.SpendRefusedError as exc:
            refused = exc
    why = "" if may_use_reserve else "; the held reserve is the operator's to release"
    raise spend.SpendRefusedError(f"{refused} after the cuts {cuts}{why}")


def _without(plan: tuple[spend.PlannedCall, ...], cut: str) -> tuple[spend.PlannedCall, ...]:
    if cut == PERTURBATION_LINE:
        return tuple(replace(c, count=-(-c.count // SMALLER_CHECK)) if c.line == cut else c for c in plan)
    return tuple(c for c in plan if c.line != cut)


# ---- Claude, in process ---------------------------------------------------------------------------------------------


def connect(
    dsn: str, environment: Mapping[str, str], plan: Sequence[spend.PlannedCall], *, batch: bool,
    replies: MutableMapping[str, Reply], ledger: spend.SpendLedger, mode_source: Mapping[str, str] | None = None,
    prices: Mapping[tuple[str, str], spend.Price] | None = None, hold_reserve: bool = True,
) -> EvaluationClaude:  # fmt: skip
    """Claude for one run, its guards in order: an evaluation database, the vendor record's pass (a model without one
    has no price), the stop rule, evaluation's key, the real-client rule. ``replies`` already paid for are replayed."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        evaluation_w(conn)
    listed = spend.read_prices() if prices is None else prices
    spend.authorize(plan, listed, ledger, hold_reserve=hold_reserve)
    mine = spend.estimate([c for c in plan if c.provider == "anthropic" and c.batch is batch], listed)
    if not mine:
        raise spend.SpendRefusedError(f"the plan has no Claude call {'by Batch' if batch else 'to stream'}")
    key = eval_key("anthropic", environment)
    return evaluation_claude(
        _Connections(dsn).connection, key, cap_micro_usd=_CAP_MICRO, batch=batch, replies=replies, environ=mode_source,
        allowance=int(mine * 1_000_000),
    )  # fmt: skip


class Unmetered:
    """The quota unit of an evaluation's caller, which has no quota: what bounds it is the stop rule."""

    async def take(self) -> None: ...
    async def refund(self) -> None: ...


def services(dsn: str, claude: EvaluationClaude, pipeline: SearchPipeline) -> ApiServices:
    """The product's services over the evaluation database; Voyage's calls are metered there too."""
    return ApiServices(_Connections(dsn), pipeline, VoyageLedger(), llm_suspension=claude.suspension, claude=claude)


def _caller(run_id: str, item_id: str) -> Caller:
    return Caller(_ACCOUNT, None, derived_uuid7(0, f"{run_id}:{item_id}"))


async def ask_turn(svc: ApiServices, run_id: str, item_id: str, question: str, *, max_documents: int = 6) -> AskTurn:
    """One golden question through the product's whole turn."""
    caller = _caller(run_id, item_id)
    turn_id = derived_uuid7(0, f"turn:{run_id}:{item_id}")
    search = SearchRequest(question, mode="hybrid", caller=caller)
    return await answer(
        svc, question, search, max_documents, Unmetered(), turn_id=turn_id, received_at=time.monotonic()
    )


async def summary_turn(svc: ApiServices, run_id: str, document_id: UUID) -> Summarized | Refused:
    """One document through the product's summary, its regeneration included."""
    caller = _caller(run_id, str(document_id))
    return await summarize(svc, document_id, cast(Any, Unmetered()), caller, Notices())


@dataclass
class Turns[T]:
    done: dict[str, T] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)  # by item: the problem's type


async def run_turns[T](
    claude: EvaluationClaude, turns: Mapping[str, Callable[[], Awaitable[T]]], *, sent: Callable[[Submitted], None],
    stored: Callable[[], None], rounds: int = 1, poll_s: float = 60.0,
    collected: Callable[[Submitted], None] | None = None,
) -> Turns[T]:  # fmt: skip
    """Every turn to its end, one after the other. With a Batch client a turn that needs a reply is held; what is held
    goes out as one Batch, at most ``rounds`` of them (2 for summaries, which may generate twice), and those turns run
    again. A turn that asks for one more reply after that is in ``failed`` as ``held_for_batch``. ``sent`` is called
    with each Batch before it is waited for. ``stored`` is called whenever calls were paid, after a streamed turn or a
    whole Batch and before that Batch is deleted at the vendor, and also when something stopped the run: the caller
    then writes the ledger rows and keeps ``claude.replies``, outside git. ``collected`` is called with each Batch once
    it is stored and deleted at the vendor: a Batch ``sent`` and never ``collected`` was lost with its session."""
    found, waiting = Turns[T](), dict(turns)
    try:
        for round_ in range(rounds + 1):
            again: dict[str, Callable[[], Awaitable[T]]] = {}
            for item_id, turn in waiting.items():
                asked = claude.asked
                try:
                    found.done[item_id] = await turn()
                except ProblemError as exc:
                    if claude.asked == asked:
                        found.failed[item_id] = exc.spec.slug
                    elif round_ < rounds:
                        again[item_id] = turn
                    else:
                        found.failed[item_id] = HELD
                if claude.paid:
                    stored()
            if not again:
                break
            batch = await claude.submit()
            if batch is None:  # pragma: no cover -- a held turn is in the Batch
                raise RuntimeError("turns were held and nothing was sent")
            sent(batch)
            await claude.collect(batch, poll_s=poll_s)
            stored()
            await claude.discard(batch.batch_id)
            if collected is not None:
                collected(batch)
            waiting = again
    finally:
        claude.held.clear()
        if claude.paid:  # whatever stopped the run, what was paid is written
            stored()
    return found


def write_replies(path: Path, replies: Mapping[str, Reply]) -> None:
    """``claude.replies`` as a file outside git, so that a stopped run goes on without paying for them again."""
    outside_git(path.parent)
    rows = {key: {**asdict(reply), "call_id": str(reply.call_id)} for key, reply in replies.items()}
    whole = path.with_suffix(".new")
    whole.write_text(json.dumps(rows) + "\n", encoding="utf-8")
    whole.replace(path)


def read_replies(path: Path) -> dict[str, Reply]:
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {
        key: Reply(**{**row, "call_id": UUID(row["call_id"]), "blocks": tuple(row["blocks"]),
                      "usage": Usage(**row["usage"])})
        for key, row in rows.items()
    }  # fmt: skip


def write_sent(path: Path, sent: Submitted) -> None:
    """A Batch under way, so that another process can collect it. It holds ids and amounts, no text."""
    calls = {str(call_id): asdict(call) for call_id, call in sent.calls.items()}
    path.write_text(json.dumps({"batch_id": sent.batch_id, "calls": calls}) + "\n", encoding="utf-8")


def read_sent(path: Path) -> Submitted:
    body = json.loads(path.read_text(encoding="utf-8"))
    return Submitted(body["batch_id"], {UUID(call_id): SentCall(**call) for call_id, call in body["calls"].items()})


def ledger_rows(
    claude: EvaluationClaude, ledger: spend.SpendLedger, clock: Clock, prices: Mapping[tuple[str, str], spend.Price],
    *, run_id: str, lines: Mapping[str, str],
) -> list[spend.LedgerRow]:  # fmt: skip
    """One row for each call in ``claude.paid``, which is emptied. ``lines`` names §10.14's line by route. The cost is
    the settled one, cache prices included; the input tokens are all that were read."""
    written, models = [], {reply.call_id: reply.model for reply in claude.replies.values()}
    while claude.paid:
        paid = claude.paid[0]
        used = paid.usage
        tokens = used.input_tokens + used.cache_read + used.cache_write_5m + used.cache_write_1h if used else 0
        written.append(ledger.record(
            prices, clock, run_id=run_id, line=lines[paid.call.route], provider="anthropic",
            model_requested=paid.call.model, model_returned=models.get(paid.call_id, paid.call.model),
            prompt_version=f"es-{paid.call.prompt_version}", input_tokens=tokens,
            output_tokens=(used.output_tokens or 0) if used else 0, batch=paid.batch,
            usd=Decimal(paid.micro_usd) / 1_000_000,
        ))  # fmt: skip
        claude.paid.pop(0)
    return written
