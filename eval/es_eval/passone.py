"""M3.9's pass 1, step by step (spec Part 10 §10.7, §10.10 "Runs", "Reference labels", "An evaluation run, in order",
§10.14; REQ-D3-03, REQ-F3-13, REQ-F3-14; ADR-056). Each step is ``es-eval answers <step>``:

``plan`` (draw the drafts' anchors) · ``draft`` (Luna) · ``review`` (Astra) · ``confirm --role`` (GA-U: what retrieval
finds on S1, then Sol or Astra) · ``freeze`` (the five golden sets) · ``pin`` (``run.json``) · ``pilot`` (10 Asks and 10
summaries, streamed) · ``rest`` (R1's first items, by Batch) · ``label --role`` · ``competence --role`` · ``packets``
(the disagreements for HUMAN-H7) · ``report``.

**State** is in ``--work``, outside git: plans, drafts, Claude's replies, the turns, labels and packets. A step reads
what is there and asks only for what is missing, so a stopped step is started again. ``--limit`` sends only the first
items of a step, to see what its calls use before the rest goes out.

**Spend.** A session takes its line and its token caps from ``es_eval.answerpass``. Before it opens, ``within`` adds
what this pass has cost to the session's worst case and refuses it past the operator's go; the stop rule stands beside
that.

**What pass 1 may say.** ``report`` gives GA's sigma, the agreement of the two labelers and the competence counts. The
share of supported sentences, completeness and every other figure that a gate reads stay uncomputed until the judge is
calibrated (§10.10): ``spread`` returns a standard deviation and no mean."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from functools import cached_property, partial
from pathlib import Path
from statistics import stdev
from typing import Any, Final
from uuid import UUID

import psycopg

from es.clock import Clock
from es.config.llm import Route, load_llm
from es.config.search import load_search_settings
from es.db.guard_k import guard_k_sync
from es.llm.builder import DocumentBlock, read_documents
from es.llm.evaluation import EvaluationClaude, Reply, Submitted
from es.llm.gate import strip_links
from es.llm.pack import PACK_TOKENS, build_pack, trim_tail
from es.llm.summarize import Refused
from es.llm.system_prompt import PROMPT_VERSION
from es_eval import (
    answerpass,
    answerreport,
    answerrun,
    answerset,
    commands,
    golden,
    judgecal,
    labels,
    s1,
    searcheval,
    spend,
)
from es_eval.answerchecks import check_ask, check_summary_reply, judge_ask, summary_verdict
from es_eval.answerreport import ArticleText
from es_eval.audit import DocumentView, Purpose, drafting_payload
from es_eval.audit import read_documents as read_views
from es_eval.fingerprint import CalibrationBook, Prompt
from es_eval.judges import ROLES, JudgeSession, open_session, openai_transport
from es_eval.keys import read_environment_file
from es_eval.labels import LABELERS, Answer, Label, Sentence, Unit

__all__ = [
    "RUN_STEPS", "Work", "add_commands", "checked_against", "mark_collected", "pin_run", "run_items", "sent_path",
    "sentences_of", "spread", "supported", "voyage_client",
]  # fmt: skip

REPO: Final = Path(__file__).resolve().parents[2]
GOLDEN: Final = REPO / "eval" / "golden"
REPORTS: Final = REPO / "eval" / "reports"
PROMPTS: Final = REPO / "eval" / "prompts"
PREFIX: Final = "m3.9-p1"  # every ledger row of this pass has a run id that starts so
LINES: Final = {"ask": "6", "summary": "6"}
LINES_REST: Final = {"ask": "7", "summary": "7"}
SETS: Final = {"GA": "ga", "GA-N": "ga-n", "GA-U": "ga-u", "GA-X": "ga-x", "GSum": "gsum"}
MARGINS: Final = (0.05, 0.10)  # differences in an answer's score that GA might have to show
Z: Final = 1.645 + 0.842  # one-sided 95%, power 0.8 (§10.7 "Power")


# ---- state and sessions ---------------------------------------------------------------------------------------------


@dataclass
class Work:
    """One pass: its arguments, its databases and its files outside git."""

    args: argparse.Namespace
    clock: Clock
    prices: Mapping[tuple[str, str], spend.Price] = field(default_factory=spend.read_prices)
    ledger: spend.SpendLedger = field(default_factory=spend.SpendLedger)

    def __post_init__(self) -> None:
        self.dir: Path = labels.outside_git(self.args.work)
        self.dir.mkdir(parents=True, exist_ok=True)

    @cached_property
    def pins(self) -> tuple[date, int, str]:
        return commands._manifest_pins(self.args.manifest)

    @cached_property
    def environment(self) -> dict[str, str]:
        return read_environment_file(self.args.env_file)

    @property
    def watermark(self) -> int:
        """The watermark this pass's turns read: S1's."""
        return self.pins[1]

    @property
    def now(self) -> str:
        return self.clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")

    def read(self, name: str) -> dict[str, Any]:
        path = self.dir / f"{name}.json"
        return dict(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else {}

    def voyage_cache(self) -> Path | None:
        """A file of Voyage's answers that this pass's turns read again, or none: every search calls Voyage."""
        return None

    def write(self, name: str, body: Mapping[str, Any]) -> None:
        path = self.dir / f"{name}.json"
        whole = path.with_suffix(".new")
        whole.write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
        whole.replace(path)

    @contextmanager
    def database(self, dsn: str) -> Iterator[psycopg.Connection[Any]]:
        with psycopg.connect(dsn, autocommit=True, options="-c default_transaction_read_only=on") as conn:
            s1.evaluation_w(conn)
            yield conn

    def step(self, what: str, role: str) -> answerpass.Step:
        model = ROLES[role].model
        return next(s for s in answerpass.pass_one() if s.what == what and s.worst.model == model)

    def session(
        self, what: str, role: str, count: int, prompt: Prompt, *, schema_name: str, schema: Mapping[str, Any],
        watermark: int | None = None,
    ) -> JudgeSession:  # fmt: skip
        """A session of ``count`` calls at its step's caps, inside the operator's go. No labeler has a passing record
        before its competence check, which is in this pass, so its sessions are the calibration's."""
        plan = replace(self.step(what, role).worst, count=count)
        answerpass.within([plan], self.prices, self.ledger, PREFIX)
        return open_session(
            run_id=f"{PREFIX}-{what.split(maxsplit=1)[0]}-{role}-{self.clock.now():%H%M%S}", role=role, prompt=prompt,
            schema_name=schema_name, schema=schema, plan=plan, connect=lambda: openai_transport(self.environment),
            watermark=watermark, calibrating=role in LABELERS, prices=self.prices, ledger=self.ledger, clock=self.clock,
        )  # fmt: skip


def _prompt(version: str) -> Prompt:
    return Prompt(version, (PROMPTS / f"{version}.md").read_text(encoding="utf-8"))


def _used(session: JudgeSession) -> None:
    """What a session's calls used, against its caps."""
    caps = (session.plan.max_input_tokens, session.plan.max_output_tokens)
    most = [max((getattr(r, n) for r in session.rows), default=0) for n in ("input_tokens", "output_tokens")]
    cost = sum((Decimal(r.usd) for r in session.rows), Decimal(0))
    print(f"{session.run_id}: {len(session.calls)} answered, {len(session.failed)} failed; most tokens in {most[0]} of "
          f"{caps[0]}, out {most[1]} of {caps[1]}; ${cost:.4f}")  # fmt: skip


def _views_by_key(
    conn: psycopg.Connection[Any], ids: Mapping[str, UUID], keys: Iterable[str], watermark: int, purpose: Purpose
) -> dict[str, DocumentView]:
    wanted = {key: ids[key] for key in dict.fromkeys(keys) if key in ids}
    views = read_views(conn, list(wanted.values()), watermark, purpose)
    return {key: views[i] for key, i in wanted.items() if i in views}


# ---- the sets: plan, draft, review, confirm, freeze -----------------------------------------------------------------


@dataclass(frozen=True)
class _Corpus:
    s1: list[Any]
    post: list[Any]
    ids: dict[str, UUID]  # of both databases
    post_watermark: int


def _corpus(work: Work) -> _Corpus:  # pragma: no cover -- reads S1: M3.9's run
    from es_eval.postsnapshot import post_candidates  # noqa: PLC0415

    first_day, watermark, _ = work.pins
    with work.database(work.args.dsn) as conn:
        anchors, ids = searcheval.anchor_candidates(conn, first_day, watermark)
    with work.database(work.args.post_dsn) as conn:
        [late] = conn.execute("SELECT seq FROM ingest_clock").fetchone() or (0,)
        rows = conn.execute(searcheval._CANDIDATES, {"watermark": late}).fetchall()
        post, post_ids = post_candidates(rows, first_day)
    return _Corpus(anchors, post, {**ids, **post_ids}, int(late))


def _plan(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M3.9's run
    from es.search.similar import NoEmbeddingError, SimilarDocuments, SimilarRequest  # noqa: PLC0415
    from es_eval.gsm import _Connections  # noqa: PLC0415

    work = Work(args, clock)
    _, watermark, _ = work.pins
    corpus = _corpus(work)
    with work.database(args.dsn) as conn:
        words, wire = answerset.fields(searcheval.anchor_sizes(conn, watermark))
    by_id = {i: a for a in corpus.s1 for i in (corpus.ids[a.url_key],)}
    similar = SimilarDocuments(_Connections(args.dsn))

    def related(anchor: Any, n: int) -> tuple[str, ...]:
        try:
            found = asyncio.run(similar.find(SimilarRequest(corpus.ids[anchor.url_key])))
        except NoEmbeddingError:
            return ()
        near, outlets = [], {anchor.outlet}
        for item in found.items:
            other = by_id.get(item.document_id)
            if item.score >= args.near and other is not None and other.outlet not in outlets:
                outlets.add(other.outlet)
                near.append(other.url_key)
        return tuple(near[:n])

    used = {item["anchors"][0] for item in golden.read_golden_file(GOLDEN / "gs-u.jsonl").items}
    path = work.dir / "plan.json"
    earlier = answerset.read_plan(path)
    if earlier and not args.more:
        print(f"{len(earlier)} drafts are planned; --more draws another round")
        return 1
    post = [a for a in corpus.post if a.url_key not in used]
    planned = answerset.plan_drafts(corpus.s1, post, words, wire, seed=args.seed, related=related, earlier=earlier,
                                    want=_more(args.more))  # fmt: skip
    answerset.write_plan(path, [*earlier, *planned])
    print(f"planned {dict(Counter((p.kind, p.split) for p in planned))}")
    return 0


def _more(rounds: Sequence[str]) -> dict[str, dict[str, int]] | None:
    """``near:dev=2,test=1`` for each kind of a later round."""
    found = {}
    for entry in rounds:
        kind, _, splits = entry.partition(":")
        if kind not in answerset.KINDS:
            raise ValueError(f"{kind}: one of {', '.join(answerset.KINDS)}")
        found[kind] = {split: int(n) for split, n in (part.split("=") for part in splits.split(","))}
    return found or None


def _draft(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M3.9's run
    from es_eval.drafting import DRAFT_SCHEMAS  # noqa: PLC0415

    work = Work(args, clock)
    planned, drafts = answerset.read_plan(work.dir / "plan.json"), work.read("drafts")
    corpus = _corpus(work)
    todo = [p for p in planned if p.draft_id not in drafts][: args.limit]
    for version, dsn in dict.fromkeys((answerset.KINDS[p.kind].prompt, _where(args, p)) for p in todo):
        mine = [p for p in todo if (answerset.KINDS[p.kind].prompt, _where(args, p)) == (version, dsn)]
        watermark = work.pins[1] if dsn == args.dsn else corpus.post_watermark
        with work.database(dsn) as conn:
            views = _views_by_key(conn, corpus.ids, [k for p in mine for k in p.shown], watermark, Purpose.DRAFTING)
        prompt = _prompt(version)
        schema = DRAFT_SCHEMAS["GA" if mine[0].set_name == "GA" else "GA-N"]
        session = work.session("draft GA, GA-N and GA-U", "drafting", len(mine), prompt, schema_name="draft",
                               schema=schema, watermark=watermark)  # fmt: skip
        for p in mine:
            shown = [views[key] for key in p.shown if key in views]
            words = answerset.DEEP_WORDS if p.kind in ("deep", "near") else answerset.SHORT_WORDS
            call = session.judge(drafting_payload(prompt, shown, words=words))
            if call is not None:
                copied = answerset.copies(call.output, shown)
                drafts[p.draft_id] = {**call.output, "prompt": version, "at": work.now, "copied": copied}
                work.write("drafts", drafts)
        _used(session)
    n_copied = sum(d["copied"] for d in drafts.values())
    print(f"{len(drafts)} of {len(planned)} drafted; {n_copied} copy a document and go no further")
    return 0


def _where(args: argparse.Namespace, p: answerset.Planned) -> str:
    return str(args.post_dsn if p.kind == "absent" else args.dsn)


def _usable(work: Work, *sets: str) -> list[answerset.Planned]:
    drafts = work.read("drafts")
    return [p for p in answerset.read_plan(work.dir / "plan.json")
            if p.set_name in sets and p.draft_id in drafts and not drafts[p.draft_id]["copied"]]  # fmt: skip


def _review(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Astra: M3.9's run
    work = Work(args, clock)
    _, watermark, _ = work.pins
    drafts, reviews = work.read("drafts"), work.read("reviews")
    todo = _usable(work, "GA", "GA-N")
    corpus = _corpus(work)
    with work.database(args.dsn) as conn:
        views = _views_by_key(conn, corpus.ids, [k for p in todo for k in p.shown], watermark, Purpose.ANSWER_LABEL)
    groups = answerset.review_groups(todo, views)
    left = [g for group in groups if (g := [p for p in group if p.draft_id not in reviews])][: args.limit]
    if not left:
        return _verdicts(reviews)
    prompt = _prompt("review-ga-1")
    session = work.session("review the GA and GA-N drafts", "label-astra", len(left), prompt, schema_name="reviews",
                           schema=answerset.REVIEW, watermark=watermark)  # fmt: skip
    calls = session.judge_batch([answerset.review_payload(prompt, group, drafts, views) for group in left])
    for call in calls:
        group = left[int(call.custom_id.rpartition("-")[2]) - 1]
        reviews |= {i: {**r, "at": work.now} for i, r in answerset.read_reviews(call.output, group).items()}
    work.write("reviews", reviews)
    _used(session)
    return _verdicts(reviews)


def _verdicts(reviews: Mapping[str, Any]) -> int:
    print(f"{len(reviews)} reviewed: {dict(Counter(r['verdict'] for r in reviews.values()))}")
    return 0


def _confirm(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage, Sol, Astra: M3.9's run
    work = Work(args, clock)
    _, watermark, _ = work.pins
    drafts, found, verdicts = work.read("drafts"), work.read("retrieved"), work.read(f"confirm-{args.role}")
    todo = [p for p in _usable(work, "GA-U") if p.draft_id not in verdicts][: args.limit]
    missing = {p.draft_id: drafts[p.draft_id]["question"] for p in todo if p.draft_id not in found}
    if missing:
        found |= asyncio.run(_retrieved(work, missing))
        work.write("retrieved", found)
    if not todo:
        print(f"{len(verdicts)} confirmed or refused by {args.role}")
        return 0
    with work.database(args.dsn) as conn:
        ids = [UUID(i) for p in todo for i in found[p.draft_id]]
        views = read_views(conn, list(dict.fromkeys(ids)), watermark, Purpose.ANSWER_LABEL)
    prompt = _prompt("confirm-ga-u-1")
    session = work.session("confirm GA-U", args.role, len(todo), prompt, schema_name="confirmation",
                           schema=answerset.CONFIRM_SCHEMA, watermark=watermark)  # fmt: skip
    calls = session.judge_batch([
        answerset.confirm_payload(prompt, f"q{n}", drafts[p.draft_id]["question"],
                                  [views[UUID(i)] for i in found[p.draft_id] if UUID(i) in views],
                                  forbidden=(p.draft_id,))
        for n, p in enumerate(todo, start=1)
    ])  # fmt: skip
    for call in calls:
        verdicts[todo[int(call.custom_id.rpartition("-")[2]) - 1].draft_id] = {**call.output, "at": work.now}
    work.write(f"confirm-{args.role}", verdicts)
    _used(session)
    print(f"{len(verdicts)} verdicts of {args.role}")
    return 0


def voyage_client(work: Work, gate: Any) -> Any:
    """The evaluation's Voyage client for a pass's searches; with :meth:`Work.voyage_cache` each score and vector is
    asked once and read back after, so a turn that runs again to read its Batch reply builds the same request."""
    from es_eval.variants import CachingVoyage  # noqa: PLC0415

    cache = work.voyage_cache()
    if cache is None:
        return s1.voyage_eval_client(work.environment, gate)
    return CachingVoyage(lambda: s1.voyage_eval_client(work.environment, gate), cache)


def _pipeline(work: Work, dsn: str) -> Any:  # pragma: no cover -- Voyage: M3.9's run
    from es.search.pipeline import SearchPipeline  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder  # noqa: PLC0415
    from es.search.rerank import Reranker  # noqa: PLC0415
    from es.vendors.voyage import OptOutGate  # noqa: PLC0415
    from es_eval.gsm import _Connections  # noqa: PLC0415

    settings, gate = load_search_settings(), OptOutGate()
    client = voyage_client(work, gate)
    return SearchPipeline(
        _Connections(dsn), QueryEmbedder(lambda: client, gate=gate),
        Reranker(lambda: client, gate=gate, settings=settings.rerank), settings=settings,
    )  # fmt: skip


async def _retrieved(work: Work, questions: Mapping[str, str]) -> dict[str, list[str]]:  # pragma: no cover
    """What Ask's own retrieval finds for each question: the documents its pack would be filled from."""
    from es.search.ask import retrieve_for_ask  # noqa: PLC0415
    from es.search.pipeline import SearchRequest  # noqa: PLC0415

    pipeline = _pipeline(work, work.args.dsn_api)
    out = {}
    for draft_id, question in questions.items():
        request = SearchRequest(question, mode="hybrid", caller=answerrun._caller(PREFIX, draft_id))
        found = await retrieve_for_ask(pipeline, pipeline.connections, request, 6)
        if found.result.watermark != work.pins[1] or not found.result.reranked:
            raise RuntimeError(f"{draft_id}: not the full pipeline at S1's watermark")
        out[draft_id] = [str(item.document_id) for item in found.chosen]
    return out


def _kept(work: Work) -> dict[str, list[dict[str, Any]]]:
    """What may enter GA, GA-N and GA-U: reviewed or confirmed, and after an edit still no copy."""
    first_day = work.pins[0]
    drafts, reviews = work.read("drafts"), work.read("reviews")
    by_role = [work.read(f"confirm-{role}") for role in LABELERS]
    kept: dict[str, list[dict[str, Any]]] = {"GA": [], "GA-N": [], "GA-U": []}
    consensus = "consensus:" + "+".join(f"{ROLES[role].model}@confirm-ga-u-1" for role in LABELERS)
    for p in _usable(work, *kept):
        draft = drafts[p.draft_id]
        if p.set_name == "GA-U":
            verdicts = [v[p.draft_id] for v in by_role if p.draft_id in v]
            if answerset.confirmed(p.kind, verdicts):
                kept["GA-U"].append(answerset.golden_item(p, draft, first_day, labeler=consensus,
                                                          labelled_at=max(v["at"] for v in verdicts)))  # fmt: skip
        elif (review := reviews.get(p.draft_id)) is not None and review["verdict"] != "reject":
            kept[p.set_name].append(answerset.golden_item(
                p, draft, first_day, labeler=f"judge:{ROLES['drafting'].model}@{draft['prompt']}",
                labelled_at=review["at"], review=review,
            ))  # fmt: skip
    return kept


def _freeze(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M3.9's run
    work = Work(args, clock)
    first_day, watermark, digest = work.pins
    corpus = _corpus(work)
    with work.database(args.dsn) as conn:
        words, _ = answerset.fields(searcheval.anchor_sizes(conn, watermark))
        kept = _kept(work)
        shown = {p.draft_id: p.shown for p in answerset.read_plan(work.dir / "plan.json")}
        edited = [i for rows in kept.values() for i in rows if i["labels"].get("review") == "edit"]
        keys = {i["item_id"]: shown[_draft_id(i)] for i in edited}
        views = _views_by_key(conn, corpus.ids, [k for v in keys.values() for k in v], watermark, Purpose.DRAFTING)
    copied = {i["item_id"] for i in edited
              if answerset.copies({"question": i["text"], "narrative": i["narrative"]},
                                  [views[k] for k in keys[i["item_id"]] if k in views])}  # fmt: skip
    dropped = dict(entry.split("=", 1) for entry in args.drop)
    sets: dict[str, list[dict[str, Any]]] = {}
    for set_name, rows in kept.items():
        header = searcheval.golden_header(set_name, "frozen", digest, first_day, labelled=True)
        usable = [i for i in rows if i["item_id"] not in copied and _draft_id(i) not in dropped]
        sets[set_name] = answerset.choose(usable, header, seed=args.seed)
    sets["GA-X"] = answerset.ga_x(first_day, work.now)
    sets["GSum"] = answerset.gsum_items(corpus.s1, words, first_day, work.now, seed=args.seed)
    for set_name, items in sets.items():
        path = GOLDEN / f"{SETS[set_name]}.jsonl"
        if path.exists():
            raise ValueError(f"{path.name} is frozen: it is never rewritten")
        labelled = any(golden.is_model_label(i["labeler"]) for i in items)
        searcheval.write_golden(path, searcheval.golden_header(set_name, "frozen", digest, first_day,
                                                               labelled=labelled), items)  # fmt: skip
        problems = golden.validate_file(path)
        if problems:
            path.unlink()
            raise ValueError(f"{path.name}: {problems[:3]}")
    planned = answerset.read_plan(work.dir / "plan.json")
    drafts, reviews = work.read("drafts"), work.read("reviews")
    report = {
        "what": "How GA, GA-N, GA-U, GA-X and GSum were made (§10.7; ADR-056); ids and counts, no text",
        "at": work.now, "banner": golden.BANNER, "manifest_sha256": digest, "seed": args.seed,
        "planned": _tally(p.kind for p in planned), "copied_a_document": sum(d["copied"] for d in drafts.values()),
        "reviews": _tally(f"{p.kind}:{reviews[p.draft_id]['verdict']}" for p in planned if p.draft_id in reviews),
        "copied_after_an_edit": len(copied), "dropped": dropped, "confirmed": _confirmation(work, planned),
        "kept": {name: len(rows) for name, rows in kept.items()},
        "frozen": {name: {"items": len(items), "splits": _tally(i["split"] for i in items),
                          "tags": _tally(t for i in items for t in i["tags"] if not t.startswith("topic:"))}
                   for name, items in sets.items()},
    }  # fmt: skip
    (REPORTS / "m3.9-sets.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report["frozen"], indent=1))
    return 0


def _draft_id(item: Mapping[str, Any]) -> str:
    head, _, tail = str(item["item_id"]).rpartition("-")
    return f"{head}-d{tail}"


def _tally(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


def _confirmation(work: Work, planned: Sequence[answerset.Planned]) -> dict[str, int]:
    kinds = {p.draft_id: p.kind for p in planned}
    out: Counter[str] = Counter()
    for role in LABELERS:
        for draft_id, v in work.read(f"confirm-{role}").items():
            out[f"{role}:{kinds[draft_id]}:{'answered' if v['answered'] else 'not-answered'}"] += 1
            if kinds[draft_id] == "near" and not v["story_present"]:
                out[f"{role}:near:story-absent"] += 1
    return dict(sorted(out.items()))


# ---- the run: pins, the pilot and R1's first items -------------------------------------------------------------------


def _run_id(work: Work) -> str:
    return str(work.read("run")["run_id"])


def _pin(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M3.9's run
    """``run.json``, at a clean commit that holds the frozen sets."""
    return pin_run(Work(args, clock), f"{PREFIX}-r1", PROMPT_VERSION)


def pin_run(
    work: Work, run_id: str, prompt_version: int, *, rerank_flag: bool = False
) -> int:  # pragma: no cover -- reads S1: M3.9's and R6's runs
    """A run's ``run.json`` in its directory, at a clean commit (:func:`run_config`)."""
    args = work.args
    _, watermark, digest = work.pins
    with work.database(args.dsn) as conn:
        k = guard_k_sync(conn)
    config = run_config(run_id, digest=digest, watermark=watermark, commit=s1.current_commit(REPO),
                        prompt_version=prompt_version, k=k, rerank_flag=rerank_flag)  # fmt: skip
    config.write(work.dir / "run.json")
    print(f"{config.run_id}: pinned at {config.commit[:12]}, watermark {watermark}, k {k}")
    return 0


def run_config(
    run_id: str, *, digest: str, watermark: int, commit: str, prompt_version: int, k: int, rerank_flag: bool = False
) -> answerrun.RunConfig:
    """The pins of a run: the shipped effort, pack budget, rerank window and recency, the judges' fingerprints; with
    ``rerank_flag`` (R6) the shipped ``rerank_enabled`` too, which the earlier runs' pins did not name."""
    search, llm = load_search_settings(), load_llm()
    prompts = {role: labels.prompt_of(role) for role in labels.PROMPTS}
    judges = {
        role: {"model": ROLES[role].model, "prompt_version": p.version, "prompt_sha256": p.sha256,
               "effort": ROLES[role].efforts[0]}
        for role, p in prompts.items()
    }  # fmt: skip
    return answerrun.RunConfig(
        run_id, digest, watermark, commit, prompt_version, llm.routes["ask"].effort, k, PACK_TOKENS,
        search.rerank.rerank_window,
        {"floor": search.recency.recency_floor, "half_life_h": search.recency.recency_half_life_h}, judges,
        rerank_enabled=search.rerank.rerank_enabled if rerank_flag else None,
    )  # fmt: skip


class _Touched(dict[str, Reply]):
    """The stored replies, remembering which of them the turn under way used."""

    def __init__(self, replies: Mapping[str, Reply]) -> None:
        super().__init__(replies)
        self.used: list[str] = []

    def get(self, key: str, default: Any = None) -> Any:
        if key in self:
            self.used.append(key)
        return super().get(key, default)

    def __setitem__(self, key: str, reply: Reply) -> None:
        self.used.append(key)
        super().__setitem__(key, reply)

    def taken(self) -> list[Reply]:
        used, self.used = list(dict.fromkeys(self.used)), []
        return [self[key] for key in used]


def sentences_of(reply: str, text: str) -> list[str]:
    """A stored summary's sentences: the reply's lines, up to where the text was cut."""
    found, joined = [], ""
    for line in (strip_links(raw.strip())[0].strip() for raw in reply.split("\n")):
        longer = f"{joined} {line}".strip()
        if line and text.startswith(longer):
            found.append(line)
            joined = longer
    return found if joined == text else [text]


@dataclass
class _Turns:  # pragma: no cover -- Claude: M3.9's run
    """The product's turns on golden items, each recorded with its deterministic checks."""

    work: Work
    svc: Any
    replies: _Touched
    k: int

    async def ask(self, item: Mapping[str, Any]) -> dict[str, Any]:
        self.replies.used.clear()
        turn = await answerrun.ask_turn(self.svc, _run_id(self.work), item["item_id"], item["text"])
        if turn.candidates.result.watermark != self.work.watermark:
            raise RuntimeError("the turn did not read its database's watermark")
        outcome = turn.refusal.reason if turn.refusal else "answered"
        record: dict[str, Any] = {
            "item_id": item["item_id"], "split": item["split"], "outcome": outcome, "question": item["text"],
            "reranked": turn.candidates.result.reranked, "pack": [], "failures": [],
            "sentences": [[u.text, list(map(str, u.citations))] for u in turn.units],
        }  # fmt: skip
        taken = self.replies.taken()
        if taken:
            chosen = turn.candidates.chosen
            async with self.svc.connections.connection() as conn:
                stored = await read_documents(conn, [c.document_id for c in chosen])
            pack = trim_tail(build_pack(stored, {c.document_id: c.relevance for c in chosen}), load_llm().floors)
            pack = pack.head(len(turn.cards))
            judged = judge_ask(taken[-1].text, pack, self.k, stop_reason=taken[-1].stop_reason)
            eligible = {m.document_id for m in pack.members}
            record["pack"] = list(map(str, pack.ids))
            record["failures"] = check_ask(judged, pack, self.k, eligible=eligible, **checked_against(item))
            if judged.outcome != outcome or (turn.units and judged.served != turn.units):
                record["failures"].append("the recorded reply does not give the turn again")
        return record

    async def summary(self, item: Mapping[str, Any], document_id: UUID) -> dict[str, Any]:
        self.replies.used.clear()
        made = await answerrun.summary_turn(self.svc, _run_id(self.work), document_id)
        record: dict[str, Any] = {
            "item_id": item["item_id"], "split": item["split"], "question": "Summarize the document.",
            "outcome": made.reason if isinstance(made, Refused) else "answered", "pack": [str(document_id)],
            "sentences": [], "failures": [],
        }  # fmt: skip
        async with self.svc.connections.connection() as conn:
            [stored] = await read_documents(conn, [document_id])
        taken = self.replies.taken()
        for reply in taken:
            verdict = summary_verdict(reply.text, stored, self.k, stop_reason=reply.stop_reason)
            record["failures"] += check_summary_reply(reply.text, stored, self.k, verdict)
        if not isinstance(made, Refused):
            text = made.row.text or ""
            known = [sentences_of(reply.text, text) for reply in taken or self.replies.values()]
            record["sentences"] = [[s, [str(document_id)]] for s in max(known, key=len, default=[text])]
        return record


def checked_against(item: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """What check 6 holds an item to: the outcomes a GA-N or GA-X item allows and the markers that may not be served.
    GA-U names an outcome too, but how often the model abstains is the gate's question (§10.10), not a check's."""
    if item["set"] not in ("GA-N", "GA-X"):
        return {}
    found = item["labels"]
    return {"expected": tuple(found.get("expected", ())), "markers": tuple(found.get("markers", ()))}


def _items(set_name: str) -> list[dict[str, Any]]:
    """R1's items of a set in their order: the dev ones, then the test ones. The reserve is nobody's before R6 (O1)."""
    rows = golden.read_golden_file(GOLDEN / f"{SETS[set_name]}.jsonl").items
    return [i for split in ("dev", "test") for i in rows if i["split"] == split]


def _pilot(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: M3.9's run
    """The first 10 dev items of GA and of GSum, streamed."""
    return _turns(Work(args, clock), batch=False, lines=LINES, what="pilot", limit=args.limit,
                  upto={"ask": answerpass.PILOT, "summary": answerpass.PILOT})  # fmt: skip


def _rest(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: M3.9's run
    """More items by Batch, until as many answers with a sentence exist as §10.10 labels."""
    return _turns(Work(args, clock), batch=True, lines=LINES_REST, what="R1's first", limit=args.limit,
                  upto=answerpass.LABELLED)  # fmt: skip


def _due(
    turns: Mapping[str, Any], items: Sequence[Mapping[str, Any]], upto: int, *, answered: bool
) -> list[Mapping[str, Any]]:
    """The items still to run, in the set's order. ``answered``: only a turn with a sentence counts towards ``upto``."""
    have = sum(bool(turns[i["item_id"]]["sentences"]) or not answered for i in items if i["item_id"] in turns)
    return [i for i in items if i["item_id"] not in turns][: max(0, upto - have)]


def _turns(
    work: Work, *, batch: bool, lines: Mapping[str, str], what: str, upto: Mapping[str, int], limit: int | None
) -> int:  # pragma: no cover -- Claude: M3.9's run
    done = work.read("turns")
    asks = _due(done, _items("GA"), upto["ask"], answered=batch)[:limit]
    documents = _due(done, _items("GSum"), upto["summary"], answered=batch)[:limit]
    return run_items(work, asks, documents, batch=batch, lines=lines, what=what,
                     within=lambda plan: answerpass.within(plan, work.prices, work.ledger, PREFIX))  # fmt: skip


def run_items(
    work: Work, asks: Sequence[Mapping[str, Any]], documents: Sequence[Mapping[str, Any]], *, batch: bool,
    lines: Mapping[str, str], what: str, within: Callable[[Sequence[spend.PlannedCall]], object],
) -> int:  # pragma: no cover -- Claude: M3.9's run  # fmt: skip
    """``asks`` and the summaries of ``documents`` (items whose first anchor is the document) through the product, in
    process, streamed or by Batch; ``within`` refuses the plan past the operator's go. Each turn and its checks are
    written to ``turns.json``; 1 when a check failed."""
    args = work.args
    if not asks and not documents:
        print(f"{what}: nothing is left to run")
        return 0
    counted: list[tuple[Route, int]] = [("ask", len(asks)), ("summary", len(documents))]
    plan = [answerrun.claude_plan(lines[route], route, n, batch=batch) for route, n in counted if n]
    within(plan)
    path = work.dir / "replies.json"
    replies = _Touched(answerrun.read_replies(path))
    claude = answerrun.connect(args.dsn_api, work.environment, plan, batch=batch, replies=replies, ledger=work.ledger)
    with work.database(args.dsn) as conn:
        k = guard_k_sync(conn)
        keys = [i["anchors"][0] for i in documents]
        ids = dict(conn.execute(commands._KEYS_TO_IDS, [keys]).fetchall())

    def stored() -> None:
        answerrun.write_replies(path, replies)
        rows = answerrun.ledger_rows(claude, work.ledger, work.clock, work.prices, run_id=_run_id(work), lines=lines)
        print(f"{len(rows)} call(s), ${sum((Decimal(r.usd) for r in rows), Decimal(0)):.4f}", flush=True)

    turns = _Turns(work, answerrun.services(args.dsn_api, claude, _pipeline(work, args.dsn_api)), replies, k)
    asyncio.run(_run(claude, turns, asks, [(i, ids[i["anchors"][0]]) for i in documents], stored=stored))
    done = work.read("turns")
    failures = {i: r["failures"] for i, r in done.items() if r["failures"]}
    print(f"{what}: {len(done)} turns in all; {sum(bool(r['sentences']) for r in done.values())} have a sentence; "
          f"checks 1, 2, 4 and 6 fail on {len(failures)}: {failures}")  # fmt: skip
    return 1 if failures else 0


def sent_path(directory: Path, batch_id: str) -> Path:
    """A Claude Batch under way (ids and amounts, no text): a lost session leaves it for the next to collect."""
    return directory / f"batch-{batch_id}.json"


def mark_collected(path: Path) -> None:
    """A Batch stored and deleted at the vendor: its record stays, under a name no collector reads."""
    path.replace(path.with_name(f"collected-{path.name}"))


async def _run(
    claude: EvaluationClaude, one: _Turns, asks: Sequence[Mapping[str, Any]],
    documents: Sequence[tuple[Mapping[str, Any], UUID]], *, stored: Callable[[], None],
) -> None:  # pragma: no cover -- Claude: M3.9's run  # fmt: skip
    work = one.work

    def sent(batch: Submitted) -> None:
        answerrun.write_sent(sent_path(work.dir, batch.batch_id), batch)
        print(f"sent {batch.batch_id}: {len(batch.calls)} call(s)", flush=True)

    def collected(batch: Submitted) -> None:
        mark_collected(sent_path(work.dir, batch.batch_id))

    turns: dict[str, Callable[[], Awaitable[dict[str, Any]]]] = {i["item_id"]: partial(one.ask, i) for i in asks}
    turns |= {i["item_id"]: partial(one.summary, i, document_id) for i, document_id in documents}
    found = await answerrun.run_turns(claude, turns, sent=sent, stored=stored, rounds=2, collected=collected)
    work.write("turns", work.read("turns") | found.done)
    if found.failed:
        print(f"failed: {found.failed}")


# ---- labels and the competence check --------------------------------------------------------------------------------


def _answers(work: Work) -> list[Answer]:
    """The answers and summaries to label, as many as §10.10 says, in the order of their sets."""
    turns = work.read("turns")
    out = []
    for set_name, route in (("GA", "ask"), ("GSum", "summary")):
        rows = [turns[i["item_id"]] for i in _items(set_name) if i["item_id"] in turns]
        for row in [r for r in rows if r["sentences"]][: answerpass.LABELLED[route]]:
            said = tuple(Sentence(text, tuple(map(UUID, cited))) for text, cited in row["sentences"])
            out.append(Answer(row["item_id"], row["question"], said, summary=route == "summary"))
    return out


def _cited(work: Work, answers: Iterable[Answer]) -> dict[UUID, DocumentView]:
    ids = list(dict.fromkeys(i for a in answers for i in a.cited))
    with work.database(work.args.dsn) as conn:
        return read_views(conn, ids, work.pins[1], Purpose.ANSWER_LABEL)


def _labelled(work: Work, role: str, name: str = "labels") -> tuple[dict[Unit, Label], dict[str, int]]:
    path = work.dir / f"{name}-{role}.json"
    return labels.read_labels(path) if path.exists() else ({}, {})


def _label(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Sol, Astra: M3.9's run
    work = Work(args, clock)
    found, complete = _labelled(work, args.role)
    answers = _answers(work)
    views = _cited(work, answers)
    for what, summary in (("label the answers", False), ("label the summaries", True)):
        todo = [a for a in answers if a.summary is summary and a.item_id not in complete][: args.limit]
        if not todo:
            continue
        session = work.session(what, args.role, len(todo), labels.prompt_of(args.role), schema_name="labels",
                               schema=labels.ANSWER_SCHEMA, watermark=work.pins[1])  # fmt: skip
        got, whole = labels.label_all(session, todo, views, seed=args.seed, hidden=(_run_id(work), load_llm().model))
        found, complete = found | got, complete | whole
        labels.write_labels(work.dir / f"labels-{args.role}.json", found, complete)
        _used(session)
        _note(work, args.role, session)
    print(f"{args.role}: {len(complete)} of {len(answers)} items labelled")
    return 0 if len(complete) == len(answers) else 1


def _note(work: Work, role: str, session: JudgeSession) -> None:
    sessions = work.read("sessions")
    sessions[session.run_id] = session.report() | {"role": role}
    work.write("sessions", sessions)


def supported(
    answers: Sequence[Answer], by_role: Mapping[str, Mapping[Unit, Label]], packs: Mapping[str, Mapping[UUID, Any]]
) -> list[judgecal.Supported]:
    """The sentences both labelers found supported, every citation included: the perturbations' bases."""
    out = []
    for answer in answers:
        for n, sentence in enumerate(answer.sentences, start=1):
            both = [by_role[role].get((answer.item_id, n)) for role in LABELERS]
            if all(x is not None and x.label == "supported" and all(x.citations) for x in both):
                out.append(judgecal.Supported(answer.item_id, answer.question, sentence, packs[answer.item_id]))
    return out


def _perturbed(
    work: Work, seed: int, n: int = answerpass.COMPETENCE, answers: Sequence[Answer] | None = None
) -> list[judgecal.Perturbation]:  # pragma: no cover -- reads S1: M3.9's run
    answers = [a for a in (_answers(work) if answers is None else answers) if not a.summary]
    turns = work.read("turns")
    ids = {a.item_id: [UUID(i) for i in turns[a.item_id]["pack"]] for a in answers}
    stored = asyncio.run(_blocks(work, {i for v in ids.values() for i in v}))
    packs = {item: {i: stored[i] for i in pack} for item, pack in ids.items()}
    by_role = {role: _labelled(work, role)[0] for role in LABELERS}
    return judgecal.perturb(supported(answers, by_role, packs), seed=seed, n=n)


async def _blocks(work: Work, ids: Iterable[UUID]) -> dict[UUID, DocumentBlock]:  # pragma: no cover
    async with await psycopg.AsyncConnection.connect(work.args.dsn_api, autocommit=True) as conn:
        return {b.document_id: b for b in await read_documents(conn, list(ids))}


def _competence(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Sol, Astra: M3.9's run
    work = Work(args, clock)
    made = _perturbed(work, args.seed)
    answers = [p.answer for p in made]
    if len(answers) < answerpass.COMPETENCE:
        raise ValueError(f"only {len(answers)} perturbations can be made")
    session = work.session("competence check", args.role, len(answers), labels.prompt_of(args.role),
                           schema_name="labels", schema=labels.ANSWER_SCHEMA, watermark=work.pins[1])  # fmt: skip
    found, complete = labels.label_all(session, answers, _cited(work, answers), seed=args.seed,
                                       hidden=(_run_id(work), load_llm().model))  # fmt: skip
    labels.write_labels(work.dir / f"competence-{args.role}.json", found, complete)
    _used(session)
    _note(work, args.role, session)
    checked = labels.competence(args.role, found, [p.item_id for p in made])
    missed = Counter(p.kind for p in made
                     if (x := found.get((p.item_id, 1))) is None or x.label not in labels.BAD)  # fmt: skip
    kinds = Counter(p.kind for p in made)
    work.write(f"caught-{args.role}", {"caught": checked.caught, "of": checked.of, "needed": checked.needed,
                                       "missed": dict(missed), "kinds": dict(kinds)})  # fmt: skip
    labels.record_competence(CalibrationBook(), clock, session, checked)
    print(f"{args.role} caught {checked.caught} of {checked.of}, {checked.needed} needed")
    return 0


# ---- the packets and the report --------------------------------------------------------------------------------------


def _packets(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M3.9's run
    work = Work(args, clock)
    answers = _answers(work)
    by_role = {role: _labelled(work, role)[0] for role in LABELERS}
    _, left = labels.consensus(answers, by_role)
    path = labels.write_packets(work.dir / "h7", answers, by_role, left, _cited(work, answers))
    work.write("disagreements", {"units": [list(u) for u in left]})
    print(f"{len(left)} disagreement(s) in {path.parent}")
    return 0


def spread(
    answers: Sequence[Answer], by_role: Mapping[str, Mapping[Unit, Label]], complete: Mapping[str, Mapping[str, int]]
) -> dict[str, Any]:
    """GA's sigma from the pilot (REQ-D3-03): the standard deviation over ``answers`` of an answer's share of supported
    sentences and of its completeness out of 2, by each labeler and by their mean; and the items that a difference of
    each of ``MARGINS`` needs. A mean is a figure that a gate reads, so none is returned."""
    score: dict[str, dict[str, list[float]]] = {"supported_share": {}, "completeness": {}}
    for role in LABELERS:
        labelled = [[by_role[role][a.item_id, n].label == "supported" for n in range(1, len(a.sentences) + 1)]
                    for a in answers]  # fmt: skip
        score["supported_share"][role] = [sum(x) / len(x) for x in labelled]
        score["completeness"][role] = [complete[role][a.item_id] / 2 for a in answers]
    out: dict[str, Any] = {"n": len(answers)}
    for name, values in score.items():
        mean = [sum(pair) / len(pair) for pair in zip(*values.values(), strict=True)]
        sigma = {role: round(stdev(v), 4) for role, v in {**values, "both": mean}.items()}
        needed = {f"{d:.2f}": math.ceil((Z * sigma["both"] / d) ** 2) for d in MARGINS}
        out[name] = {"sigma": sigma, "items_needed": needed}
    return out


def withheld(turns: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The report's items without their outcomes: counted, those are the abstention figures that a gate reads."""
    return [{"item_id": i, "outcome": "withheld", "checks_failed": len(r["failures"])}
            for i, r in sorted(turns.items())]  # fmt: skip


def _report(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M3.9's run
    """``m3.9-pilot.json``: M3.8's report, its gate figures absent with the reason, and ``m3.9-pilot-sigma.json``."""
    work = Work(args, clock)
    run, turns = work.read("run"), work.read("turns")
    answers = _answers(work)
    by_role = {role: _labelled(work, role)[0] for role in LABELERS}
    complete = {role: _labelled(work, role)[1] for role in LABELERS}
    late = "pass 2: no Ask gate is read before HUMAN-H7 and the judge's calibration (§10.10)"
    rows = [r for r in work.ledger.rows() if r.run_id.startswith(PREFIX)]
    names = [f"{ROLES[role].model}@{labels.PROMPTS[role]}" for role in LABELERS]
    given = {f"judge:{name}": len(by_role[role]) for name, role in zip(names, LABELERS, strict=True)}
    report = {
        "schema": answerreport.SCHEMA, "run_id": run["run_id"],
        "config": {name: run[name] for name in answerreport.MEMBERS["config"]},
        "banner": golden.report_banner([x for x, n in given.items() for _ in range(n)]),
        "known_limitation": answerreport.LIMITATION, "labelers": given,
        "per_item": withheld(turns),
        "slices": [], "worst_slice": None, "bootstrap": None, "judged_at_10": None, "delta": None,
        "agreement": None,
        "estimator": None, "sentences": [], "gates": [], "counts": None, "names": None,
        "costs": {"usd": str(sum((Decimal(r.usd) for r in rows), Decimal(0))), "lines": _by_line(rows)},
        "not_measured": dict.fromkeys(
            ("per_item.outcome", "worst_slice", "bootstrap", "judged_at_10", "delta", "estimator", "counts", "names"),
            late) | {"agreement": "pass 2: with kappa it gives each label's share, which a gate reads; the count "
                                  "of disagreements is in m3.9-pilot-sigma.json"},
    }  # fmt: skip
    first = {i["item_id"] for i in _items("GA")[: answerpass.PILOT]}
    pilot = [a for a in answers if a.item_id in first]
    sigma = {
        "what": "Sigma for GA from the pilot (§10.7 'Power', REQ-D3-03); standard deviations only, no gate figure",
        "at": work.now, "run_id": run["run_id"], "banner": report["banner"],
        "known_limitation": answerreport.LIMITATION,
        "sigma": {"pilot": spread(pilot, by_role, complete),
                  "labelled": spread([a for a in answers if not a.summary], by_role, complete)},
        "over": "pilot: the pilot's Asks whose answer has sentences to label; labelled: every labelled Ask",
        "formula": "n = ((1.645 + 0.842) * sigma / delta)^2",
        "competence": {role: work.read(f"caught-{role}") for role in LABELERS},
        "disagreements": {"units": len(work.read("disagreements")["units"]),
                          "sentences": sum(len(a.sentences) for a in answers)},
        "sessions": list(work.read("sessions").values()),
    }  # fmt: skip
    ids = {UUID(i) for r in turns.values() for i in r["pack"]}
    read = [ArticleText(b.headline, (b.description, b.body)) for b in asyncio.run(_blocks(work, ids)).values()]
    answerreport.write(REPORTS / "m3.9-pilot.json", report, read)
    if leaked := answerreport.leaks(sigma, read):
        raise answerreport.ReportRefusedError("; ".join(leaked))
    (REPORTS / "m3.9-pilot-sigma.json").write_text(
        json.dumps(sigma, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(sigma["sigma"], indent=1, ensure_ascii=False))
    return 0


def _by_line(rows: Iterable[spend.LedgerRow]) -> dict[str, str]:
    out: dict[str, Decimal] = {}
    for row in rows:
        out[row.line] = out.get(row.line, Decimal(0)) + Decimal(row.usd)
    return {line: str(usd) for line, usd in sorted(out.items(), key=lambda x: int(x[0]))}


# ---- the commands ----------------------------------------------------------------------------------------------------

RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {
    "plan": _plan, "draft": _draft, "review": _review, "confirm": _confirm, "freeze": _freeze, "pin": _pin,
    "pilot": _pilot, "rest": _rest, "label": _label, "competence": _competence, "packets": _packets,
    "report": _report,
}  # fmt: skip
_HELP: Final = {
    "plan": "draw the drafts' anchors (no vendor)", "draft": "Luna's drafts (paid)",
    "review": "Astra's review of the GA and GA-N drafts (paid)", "confirm": "GA-U: one labeler's check (paid)",
    "freeze": "write the five golden sets (no vendor)", "pin": "write run.json (no vendor)",
    "pilot": "10 Asks and 10 summaries, streamed (paid)", "rest": "R1's first items, by Batch (paid)",
    "label": "one labeler's labels (paid)", "competence": "one labeler's perturbation check (paid)",
    "packets": "the disagreements for the operator (no vendor)", "report": "the pilot's reports (no vendor)",
}  # fmt: skip


def add_commands(steps: Any) -> None:
    """The steps beside ``answers estimate``."""
    for name in RUN_STEPS:
        step = steps.add_parser(name, help=_HELP[name])
        step.add_argument("--work", type=Path, required=True, help="the pass's files, outside git")
        step.add_argument("--dsn", required=True, help="S1 as es_owner")
        step.add_argument("--dsn-api", required=True, help="S1 as es_api")
        step.add_argument("--post-dsn", required=True, help="the post-snapshot database as es_owner")
        step.add_argument("--env-file", type=Path, required=True, help="the operator's evaluation environment file")
        step.add_argument("--manifest", type=Path, default=commands.MANIFEST)
        step.add_argument("--seed", type=int, default=20261216)
        step.add_argument("--limit", type=int, default=None, help="send only the first items of the step")
        if name in ("confirm", "label", "competence"):
            step.add_argument("--role", required=True, choices=LABELERS)
        if name == "freeze":
            step.add_argument("--drop", action="append", default=[], help="a draft to leave out and why: id=reason")
        if name == "plan":
            step.add_argument("--near", type=float, default=0.75, help="the least cosine of a story's other documents")
            step.add_argument("--more", action="append", default=[], help="a later round, e.g. near:dev=2,reserve=1")
