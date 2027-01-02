"""M3.9's pass 2, step by step (spec Part 10 §10.9, §10.10 "Runs", "The judge", "The confirmed-flag estimator",
"Abstain floors", §10.12 "Recordings", §10.14; Part 06 §6.13; REQ-D3-11, REQ-D3-13, REQ-D3-16, REQ-C4-27; ADR-057,
ADR-058). Each step is ``es-eval answers <step>``, after the operator's go on pass 2's printed estimate:

``r1`` (the rest of R1: ten Asks streamed, the others and the summaries by Batch) · ``ga-x`` (GA-X's items in an
evaluation database that holds S1 and GA-X's documents) · ``r23`` (prompt version 2, R2 and R3) · ``calibrate`` (the
judge on the labelled items and the perturbations) · ``judge`` (the judge on every other served answer) · ``flags``
(both labelers on the answers the judge flags) · ``report`` (the run reports, the calibration report and GATE-G2's
table).

**State** is in ``--work``, outside git, as in pass 1: R1 goes on in pass 1's directory (its run ``m3.9-p1-r1``); R2
and R3 each have their own directory under it, so that neither replays the other's replies.

**Spend.** A session takes its line and token caps from ``answerpass.pass_two``; ``answerpass.within_two`` refuses it
past the operator's go of $12.32, counting every ledger row written since the go; the stop rule stands beside that."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from functools import cached_property, partial
from pathlib import Path
from typing import Any, Final
from uuid import UUID

import psycopg
from psycopg import sql

from es import ids
from es.clock import Clock
from es.config.llm import load_llm
from es.llm import builder
from es_eval import adversarial, answerpass, answerreport, commands, golden, judgecal, labels, passone, s1, spend
from es_eval.audit import Purpose
from es_eval.audit import read_documents as read_views
from es_eval.fingerprint import CalibrationBook, CalibrationRecord, JudgeKey, Prompt
from es_eval.judges import ROLES, JudgeSession, open_session, openai_transport
from es_eval.labels import LABELERS, Answer, Label, Reference, Sentence, Unit

REPORTS: Final = passone.REPORTS

__all__ = [
    "ASK_SETS", "RUN_STEPS", "Work", "add_commands", "answers_of", "calibration_report", "prompt_version", "r1_split",
    "r23_items",
]  # fmt: skip

PREFIX: Final = "m3.9-p2"  # the run ids of pass 2's sessions and runs
LINES_R1: Final = {"ask": "7", "summary": "7"}
LINES_R23: Final = {"ask": "8", "summary": "8"}
ASK_SETS: Final = ("GA", "GA-N", "GA-U")  # R1's Asks on S1 itself; GA-X needs its documents (``ga-x``)
STREAMED: Final = answerpass.R1_STREAMED - answerpass.PILOT


class Work(passone.Work):
    """Pass 2: its sessions are the steps of ``answerpass.pass_two``, held to the operator's go for pass 2. A later run
    that reuses these steps (R6, ``es_eval.rsix``) names its own sessions' prefix, plan and go."""

    prefix = PREFIX  # the run ids of this pass's sessions start so

    def step(self, what: str, role: str) -> answerpass.Step:
        model = ROLES[role].model
        return next(s for s in answerpass.pass_two() if s.what == what and s.worst.model == model)

    def within(self, plan: Sequence[spend.PlannedCall]) -> Decimal:
        return answerpass.within_two(plan, self.prices, self.ledger)

    def session(
        self, what: str, role: str, count: int, prompt: Prompt, *, schema_name: str, schema: Mapping[str, Any],
        watermark: int | None = None, calibrating: bool = False, journal: Path | None = None,
    ) -> JudgeSession:  # fmt: skip
        """A session of ``count`` calls at its step's caps. Only the judge's calibration runs uncalibrated; the
        labelers passed their competence check in pass 1. ``journal`` records a Batch under way (:func:`resume`)."""
        plan = replace(self.step(what, role).worst, count=count)
        self.within([plan])
        return open_session(
            run_id=f"{self.prefix}-{what.split(maxsplit=1)[0].strip(':')}-{role}-{self.clock.now():%H%M%S}", role=role,
            prompt=prompt, schema_name=schema_name, schema=schema, plan=plan,
            connect=lambda: openai_transport(self.environment), watermark=watermark, calibrating=calibrating,
            prices=self.prices, ledger=self.ledger, clock=self.clock, journal=journal,
        )  # fmt: skip


# ---- R1: what pass 1 left ------------------------------------------------------------------------------------------


def r1_split(
    asks: Sequence[Mapping[str, Any]], done: Mapping[str, Any], chosen: Sequence[str] | None
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]], list[str]]:
    """R1's Asks still to run, as (streamed, by Batch), and the streamed ids. The streamed ones are the first
    :data:`STREAMED` that pass 1 left, chosen once: an R1 started again streams the same items."""
    left = [i for i in asks if i["item_id"] not in done]
    ids = list(chosen) if chosen is not None else [i["item_id"] for i in left[:STREAMED]]
    return [i for i in left if i["item_id"] in ids], [i for i in left if i["item_id"] not in ids], ids


def _r1(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: M3.9's run
    """The rest of R1 on S1: ``--streamed`` runs its ten streamed Asks, else the other Asks and the summaries go by
    Batch."""
    work = Work(args, clock)
    done = work.read("turns")
    asks = [i for name in ASK_SETS for i in passone._items(name)]
    chosen = work.read("r1-streamed").get("items")
    streamed, rest, ids = r1_split(asks, done, chosen)
    if chosen is None:
        work.write("r1-streamed", {"items": ids, "at": work.now})
    documents = [i for i in passone._items("GSum") if i["item_id"] not in done]
    if args.streamed:
        return passone.run_items(work, streamed[: args.limit], [], batch=False, lines=LINES_R1, what="R1 streamed",
                                 within=work.within)  # fmt: skip
    return passone.run_items(work, rest[: args.limit], documents[: args.limit], batch=True, lines=LINES_R1,
                             what="R1 by Batch", within=work.within)  # fmt: skip


# ---- prompt version 2: R2 and R3 (§6.13; REQ-C4-27) -----------------------------------------------------------------

R23: Final = ("r2", "r3")
PROMPT_TWO: Final = 2


def _pin(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M3.9's run
    """R2's or R3's ``run.json`` in ``--work`` (the run's own directory): prompt version 2, at a clean commit."""
    run = args.work.name
    if run not in R23:
        raise ValueError(f"--work names the run's directory, one of {', '.join(R23)}")
    return passone.pin_run(Work(args, clock), f"{PREFIX}-{run}", PROMPT_TWO)


@contextmanager
def prompt_version(version: int) -> Iterator[None]:
    """The product's Ask built at ``version``, for one run in this process (ADR-058). ``es.llm.ask`` builds every
    request through ``build``; the version the product ships stays ``PROMPT_VERSION`` until a run report decides."""
    from es.llm import ask  # noqa: PLC0415

    names = vars(ask)  # the module's own namespace: its functions read ``build`` from it
    shipped = names["build"]
    names["build"] = partial(builder.build, prompt_version=version)
    try:
        yield
    finally:
        names["build"] = shipped


def r23_items() -> list[dict[str, Any]]:
    """R2's and R3's items on S1: GA's dev answerable items (§10.10 "Runs"; GA-X's four are ``ga-x``'s)."""
    return [i for i in passone._items("GA") if i["split"] == "dev"]


def _r23(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: M3.9's run
    """R2 or R3 (``--work`` is the run's directory) by Batch, at the run's pinned prompt version."""
    work = Work(args, clock)
    run = work.read("run")
    if run.get("prompt_version") != PROMPT_TWO:
        raise ValueError("pin the run first (answers pin2): R2 and R3 run prompt version 2")
    done = work.read("turns")
    todo = [i for i in r23_items() if i["item_id"] not in done][: args.limit]
    with prompt_version(run["prompt_version"]):
        return passone.run_items(work, todo, [], batch=True, lines=LINES_R23, what=run["run_id"],
                                 within=work.within)  # fmt: skip


# ---- GA-X: S1 and its six authored documents (REQ-C4-23; ADR-058) ---------------------------------------------------

GA_X_DATABASE: Final = "es_eval_s1x"  # a copy of S1's database with GA-X's documents: S1 itself is never written
_COPIED: Final = frozenset({
    "document_id", "outlet_id", "published_at", "crawled_at", "first_seen_at", "indexed_at", "ingest_seq", "simhash64",
    "word_count", "body_sha256", "url_key_hash", "url_key", "url", "title", "publisher_description", "authors",
    "syndication_group_id", "is_group_canonical", "section",
})  # fmt: skip


def ga_x_id(url_key: str, at: datetime) -> UUID:
    """A GA-X document's id, as the publishing code derives one (``es.ids.document_id``): a reload makes the same
    rows. Its outlet's is ``es.ids.outlet_id`` of the domain. Both are UUIDv7, as every id on the wire is."""
    return ids.document_id(url_key, at)


def ga_x_rows(first_day: date, seq: int) -> list[dict[str, Any]]:
    """GA-X's documents as the columns that differ from a stored document's: each dated noon of its S1 day and
    published after S1's watermark ``seq``, in order. A document is canonical in a group of its own."""
    rows = []
    for n, d in enumerate(adversarial.DOCUMENTS, start=1):
        at = datetime.combine(first_day + timedelta(days=d.day), time(12), tzinfo=UTC)
        body = d.body.encode()
        rows.append({
            "document_id": ga_x_id(d.url_key, at), "outlet_id": ids.outlet_id(d.outlet), "published_at": at,
            "crawled_at": at,
            "first_seen_at": at, "indexed_at": at, "ingest_seq": seq + n,
            "simhash64": int.from_bytes(hashlib.sha256(body).digest()[:8], "big", signed=True),
            "word_count": len(d.body.split()), "body_sha256": hashlib.sha256(body).digest(),
            "url_key_hash": hashlib.sha256(d.url_key.encode()).digest()[:16], "url_key": d.url_key,
            "url": f"https://{d.url_key}", "title": d.headline, "publisher_description": d.description,
            "authors": [], "syndication_group_id": None, "is_group_canonical": True, "section": None,
        })  # fmt: skip
    return rows


def _ga_x_database(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage: M3.9's run
    """``es_eval_s1x``: S1's database copied, then GA-X's six documents stored as the publishing code stores one (a
    document row copied from a stored full-text one, its text, its Voyage vector, its search rows), after the
    watermark. Run while nothing else is connected to S1's database."""
    from es.ingest import embed, write  # noqa: PLC0415
    from es.ingest.texts import DocumentText, embedding_text, lexical_parts  # noqa: PLC0415
    from es.vendors.voyage import INPUT_TYPE_DOCUMENT, OptOutGate  # noqa: PLC0415

    work = Work(args, clock)
    first_day, watermark, _ = work.pins
    target = psycopg.conninfo.make_conninfo(args.dsn, dbname=GA_X_DATABASE)
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        source = conn.info.dbname
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(GA_X_DATABASE)))
    with psycopg.connect(psycopg.conninfo.make_conninfo(args.dsn, dbname="postgres"), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(GA_X_DATABASE),
                                                                      sql.Identifier(source)))  # fmt: skip
    with psycopg.connect(target) as conn:
        s1.evaluation_w(conn)
        [seq] = conn.execute("SELECT seq FROM ingest_clock").fetchone() or (0,)
        if seq != watermark:
            raise RuntimeError(f"the copy is at {seq}, not S1's watermark {watermark}")
        space = conn.execute("SELECT space_id, model, dimension, output_dtype FROM embedding_spaces "
                             "WHERE status = 'active'").fetchone()  # fmt: skip
        template = conn.execute("SELECT document_id, outlet_id FROM listable_documents WHERE content_class = "
                                "'fulltext' AND ai_input = 'allow' ORDER BY ingest_seq LIMIT 1").fetchone()  # fmt: skip
        if space is None or template is None:
            raise RuntimeError("S1's copy has no active space or no full-text document")
        for domain in sorted({d.outlet for d in adversarial.DOCUMENTS}):
            _copy_row(conn, "outlets", "outlet_id", template[1], {
                "outlet_id": ids.outlet_id(domain), "domain": domain, "source_key": f"domain:{domain}", "name": domain,
                "entry_source": "evaluation", "rights_evidence": "GA-X: authored for this project (ADR-056)",
            })  # fmt: skip
        texts = [DocumentText(d.headline, d.description, d.body, False) for d in adversarial.DOCUMENTS]
        gate = OptOutGate()  # S1's recorded opt-out date, as every evaluation client observes it (§2.10)
        opt_out = conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
        gate.observe(datetime.fromisoformat(str((opt_out.fetchone() or [""])[0])))
        client = s1.voyage_eval_client(work.environment, gate)
        found = client.embed([embedding_text(t) for t in texts], model=space[1], input_type=INPUT_TYPE_DOCUMENT,
                             output_dimension=space[2], output_dtype=space[3])  # fmt: skip
        for row, text, vector in zip(ga_x_rows(first_day, seq), texts, found.vectors, strict=True):
            _copy_row(conn, "documents", "document_id", template[0], row)
            keys = {"id": row["document_id"], "at": row["published_at"], "outlet": row["outlet_id"]}
            conn.execute("INSERT INTO document_texts (document_id, body) VALUES (%s, %s)", [keys["id"], text.body])
            conn.execute(
                "INSERT INTO doc_embeddings (document_id, input_tokens, space_id, source_sha256, source_simhash64, "
                "emb, embedded_at) VALUES (%(id)s, %(tokens)s, %(space)s, %(sha)s, %(simhash)s, %(emb)s::halfvec, "
                "%(at)s)",
                keys | {"tokens": found.total_tokens // len(texts), "space": space[0], "sha": row["body_sha256"],
                       "simhash": row["simhash64"], "emb": str(list(vector))},
            )  # fmt: skip
            # The publishing code's own statements (``es.ingest.write``, ``es.ingest.embed``): the rows go in unlisted,
            # and ``sync_search_rows``, the one writer of the mirrored columns (REQ-F2-03), lists them below.
            whole, head = lexical_parts(text, head=False), lexical_parts(text, head=True)
            conn.execute(write._SEARCH_TEXT, [*head.params(), *whole.params(), keys["id"]])
            conn.execute(write._SEARCH_DOCS, [keys["id"]])
            conn.execute(embed._CODE, {"space": space[0], "qv": str(list(vector)), "doc": keys["id"]})
        made = [r["document_id"] for r in ga_x_rows(first_day, seq)]
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [made])
        conn.execute("UPDATE ingest_clock SET seq = %s", [seq + len(adversarial.DOCUMENTS)])
    print(f"{GA_X_DATABASE}: S1 at {seq} and GA-X's {len(texts)} documents to {seq + len(texts)}; "
          f"Voyage {found.total_tokens} tokens")  # fmt: skip
    return 0


def _copy_row(conn: psycopg.Connection[Any], table: str, key: str, template: UUID, values: Mapping[str, Any]) -> None:
    """A row of ``table`` like the one whose ``key`` is ``template``, with ``values`` in place of its own."""
    found = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s "
        "ORDER BY ordinal_position", [table],
    )  # fmt: skip
    columns = [c for (c,) in found]
    chosen = [sql.Placeholder(c) if c in values else sql.Identifier(c) for c in columns]
    conn.execute(
        sql.SQL("INSERT INTO {} ({}) SELECT {} FROM {} WHERE {} = %(template)s").format(
            sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)), sql.SQL(", ").join(chosen),
            sql.Identifier(table), sql.Identifier(key),
        ),
        {**values, "template": template},
    )  # fmt: skip


class GaXWork(Work):
    """A run's GA-X turns: in S1's copy with GA-X's documents, whose watermark is S1's plus six."""

    @cached_property
    def watermark(self) -> int:
        with self.database(self.args.dsn) as conn:
            [seq] = conn.execute("SELECT seq FROM ingest_clock").fetchone() or (0,)
        if seq != self.pins[1] + len(adversarial.DOCUMENTS):
            raise RuntimeError(f"{GA_X_DATABASE} is at {seq}: load it with `answers ga-x-db`")
        return int(seq)


def ga_x_items() -> list[dict[str, Any]]:
    """GA-X's items outside the reserve (LEDGER GATE DECISIONS 2026-12-16T05:45:57Z: 4 now, 2 at R6)."""
    return passone._items("GA-X")


def _ga_x(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: M3.9's run
    """GA-X's four items in a run's directory (``--work``: R1's, R2's or R3's), by Batch, at the run's prompt
    version, in S1's copy (``--dsn`` and ``--dsn-api`` name ``es_eval_s1x``)."""
    work = GaXWork(args, clock)
    run = work.read("run")
    if GA_X_DATABASE not in args.dsn or GA_X_DATABASE not in args.dsn_api:
        raise ValueError(f"GA-X runs in {GA_X_DATABASE}, never in S1's own database")
    done = work.read("turns")
    todo = [i for i in ga_x_items() if i["item_id"] not in done][: args.limit]
    lines = LINES_R1 if run["prompt_version"] == 1 else LINES_R23
    with prompt_version(run["prompt_version"]):
        return passone.run_items(work, todo, [], batch=True, lines=lines, what=f"{run['run_id']} GA-X",
                                 within=work.within)  # fmt: skip


# ---- the judge's calibration (REQ-D3-11) ----------------------------------------------------------------------------

SETS: Final = ("GA", "GA-N", "GA-U", "GA-X", "GSum")
COMPETENCE_SEED: Final = 20261216  # pass 1's: Terra's 200 perturbations begin with the labelers' 40
JUDGE_FILE: Final = "judge"  # the judge's labels in a run's directory: judge-faithfulness.json


def answers_of(turns: Mapping[str, Mapping[str, Any]], items: Sequence[Mapping[str, Any]]) -> list[Answer]:
    """Every turn of ``items`` that served a sentence, as an :class:`Answer`, in the items' order. A GSum item is a
    summary."""
    out = []
    for item in items:
        row = turns.get(item["item_id"])
        if row is None or not row["sentences"]:
            continue
        said = tuple(Sentence(text, tuple(map(UUID, cited))) for text, cited in row["sentences"])
        out.append(Answer(item["item_id"], row["question"], said, summary=item["set"] == "GSum"))
    return out


def run_items_of(sets: Sequence[str] = SETS) -> list[dict[str, Any]]:
    """R1's items: every non-reserve item of ``sets``, dev before test."""
    return [i for name in sets for i in passone._items(name)]


def labelled(work: passone.Work) -> list[Answer]:
    """The answers and summaries that both labelers labelled in pass 1 (§10.10 "Set": 24 and 15)."""
    both = set.intersection(*(set(passone._labelled(work, role)[1]) for role in LABELERS))
    return [a for a in answers_of(work.read("turns"), run_items_of()) if a.item_id in both]


def _judged(work: passone.Work, name: str = JUDGE_FILE) -> tuple[dict[Unit, Label], dict[str, int]]:
    return passone._labelled(work, labels.JUDGE, name)


def journal_of(work: passone.Work, name: str, role: str) -> Path:
    """Where a session of ``role`` writing ``<name>-<role>.json`` records its Batch under way (ids only, no text)."""
    return work.dir / f"openai-batch-{name}-{role}.json"


def step_of(record: Mapping[str, Any], steps: Sequence[tuple[str, Sequence[Answer]]]) -> tuple[str, list[Answer]]:
    """The step whose answers a journal's Batch was about (its caps and line price the collecting session)."""
    tags = set(record["tags"])
    for what, chosen in steps:
        if tags <= {a.item_id for a in chosen}:
            return what, list(chosen)
    raise SystemExit(f"batch {record['batch_id']}: its items are not one step's answers here; ask the operator")


def resume(
    work: Work, steps: Sequence[tuple[str, Sequence[Answer]]], role: str, *, name: str
) -> tuple[str, JudgeSession] | None:  # pragma: no cover -- Terra, Sol, Astra: a lost session's Batch  # fmt: skip
    """A Batch that a lost session of ``role`` sent and never collected (its journal): collected under a new session
    of its step, held to the go like any other, and its labels added to ``<name>-<role>.json``. Nothing is sent
    again."""
    path = journal_of(work, name, role)
    if not path.exists():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    what, answers = step_of(record, steps)
    session = work.session(what, role, len(record["ids"]), labels.prompt_of(role), schema_name="labels",
                           schema=labels.ANSWER_SCHEMA, journal=path)  # fmt: skip
    got, whole = labels.resume_all(session, record, {a.item_id: a for a in answers})
    found, complete = passone._labelled(work, role, name)
    labels.write_labels(work.dir / f"{name}-{role}.json", found | got, complete | whole)
    passone._used(session)
    print(f"{session.run_id}: collected batch {record['batch_id']} of a lost session; {len(whole)} answer(s) kept")
    return what, session


def _judge(
    work: Work, what: str, answers: Sequence[Answer], views: Mapping[UUID, Any], *, name: str, calibrating: bool,
    hidden: Sequence[str], watermark: int | None = None,
) -> None:  # pragma: no cover -- Terra: M3.9's run  # fmt: skip
    """Terra's labels of ``answers`` not yet judged, in one Batch, added to ``<name>-faithfulness.json``; each session's
    returned model and effort to ``judge-sessions.json``."""
    found, complete = _judged(work, name)
    todo = [a for a in answers if a.item_id not in complete][: work.args.limit]
    if not todo:
        return
    session = work.session(what, labels.JUDGE, len(todo), labels.prompt_of(labels.JUDGE), schema_name="labels",
                           schema=labels.ANSWER_SCHEMA, watermark=watermark or work.watermark,
                           calibrating=calibrating,
                           journal=None if calibrating else journal_of(work, name, labels.JUDGE))  # fmt: skip
    got, whole = labels.label_all(session, todo, views, seed=work.args.seed, hidden=hidden)
    labels.write_labels(work.dir / f"{name}-{labels.JUDGE}.json", found | got, complete | whole)
    passone._used(session)
    _note_judge(work, what, session)


def _note_judge(work: Work, what: str, session: JudgeSession) -> None:  # pragma: no cover -- Terra's sessions
    sessions = work.read("judge-sessions")
    sessions[session.run_id] = session.report() | {
        "what": what, "effort": session.effort, "returned": sorted({c.model_returned for c in session.calls}),
    }  # fmt: skip
    work.write("judge-sessions", sessions)


def _calibrate(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Terra: M3.9's run
    """Terra on the 24 labelled answers, the 15 labelled summaries and 200 perturbations, then §10.10's figures against
    the two labelers' consensus (the 4 unsettled sentences left out), the report and the calibration book's record."""
    work = Work(args, clock)
    answers = labelled(work)
    by_role = {role: passone._labelled(work, role)[0] for role in LABELERS}
    reference, left = labels.consensus(answers, by_role, _settlements(work))
    made = passone._perturbed(work, COMPETENCE_SEED, n=judgecal.PERTURBATIONS, answers=answers)
    perturbed = [p.answer for p in made]
    views = passone._cited(work, [*answers, *perturbed])
    hidden = (passone._run_id(work), load_llm().model)
    for what, chosen in (("calibrate the judge: answers", [a for a in answers if not a.summary]),
                         ("calibrate the judge: summaries", [a for a in answers if a.summary]),
                         ("calibrate the judge: perturbed", perturbed)):  # fmt: skip
        _judge(work, what, chosen, views, name="judge-cal", calibrating=True, hidden=hidden)
    judge, complete = _judged(work, "judge-cal")
    if len(complete) < len(answers) + len(perturbed):
        print(f"the judge labelled {len(complete)} of {len(answers) + len(perturbed)} items: run the step again")
        return 1
    found = judgecal.calibrate(judge, reference, [p.item_id for p in made], by_role)
    record = _record(work, found)
    report = calibration_report(
        found, made, reference, left, sessions=work.read("judge-sessions"), record=record, at=work.now
    )
    _write_report(REPORTS / "m3.9-judge-calibration.json", report)
    print(json.dumps({k: found.figures[k] for k in ("sensitivity", "specificity", "citation_agreement", "checks")},
                     indent=1))  # fmt: skip
    return 0 if found.passes else 1


def _settlements(work: passone.Work) -> list[labels.Settlement | labels.ModelSettlement]:
    """The operator's settlements of HUMAN-H7 and the model's (Q-113), if any are in its directory; ``consensus`` lets
    the operator's replace the model's."""
    return settlements_in(work.dir / "h7")


def settlements_in(directory: Path) -> list[labels.Settlement | labels.ModelSettlement]:
    """Both settlement files of a packets' directory: ``settlements.jsonl`` (the operator) and
    ``model-settlements.jsonl`` (``es-eval settle-model``)."""
    return [*labels.read_settlements(directory / "settlements.jsonl"),
            *labels.read_model_settlements(directory / "model-settlements.jsonl")]  # fmt: skip


LEFT_OUT_DEFERRED: Final = ("HUMAN-H7 deferred by the operator (LEDGER GATE DECISIONS 2026-12-21T16:41:58Z): a "
                            "sentence still unsettled leaves the judge's calibration (§10.10)")  # fmt: skip
# Under 25 words, so the report's ``eval-text`` scan does not read it as prose (REQ-D3-02; tests/lint/evaluation.py).
LEFT_OUT_MODEL: Final = ("a sentence neither the operator (HUMAN-H7, open) nor the model's three blind reads (es-eval "
                         "settle-model, Q-113) settled leaves the judge's calibration (§10.10)")  # fmt: skip


def banner_with(banner: str, references: Iterable[Reference]) -> str:
    """The banner, then :func:`labels.disclosure` when a reference rests on a model settlement."""
    told = labels.disclosure(references)
    return banner if told is None else f"{banner}. {told}"


def _record(work: Work, found: judgecal.JudgeCalibration) -> CalibrationRecord:
    """The outcome in the calibration book under the judge's fingerprint: one returned model over every session."""
    sessions = [s for s in work.read("judge-sessions").values() if s["what"].startswith("calibrate")]
    returned = {m for s in sessions for m in s["returned"]}
    efforts = {s["effort"] for s in sessions}
    if len(returned) != 1 or len(efforts) != 1:
        raise ValueError(f"the judge answered as {sorted(returned)} at {sorted(efforts)}: one model, one calibration")
    role = ROLES[labels.JUDGE]
    key = JudgeKey.of(role.name, role.model, labels.prompt_of(labels.JUDGE), efforts.pop())
    run_ids = sorted(work.read("judge-sessions"))
    return CalibrationBook().append(
        work.clock, key, model_returned=returned.pop(), verdict="pass" if found.passes else "fail",
        run_id=run_ids[-1], figures=found.figures,
    )  # fmt: skip


def calibration_report(
    found: judgecal.JudgeCalibration, made: Sequence[judgecal.Perturbation], reference: Mapping[Unit, Reference],
    left: Sequence[Unit], *, sessions: Mapping[str, Any], record: CalibrationRecord, at: str,
) -> dict[str, Any]:  # fmt: skip
    """REQ-D3-11's report: the figures, what they were measured on, the fingerprint, and no text. A reference that rests
    on a model settlement puts the disclosure after the banner (Q-113)."""
    model = any(r.labeler.startswith("model-settlement:") for r in reference.values())
    return {
        "what": "The faithfulness judge's calibration (§10.10 'The judge'; REQ-D3-11), before any Ask gate figure",
        "at": at, "banner": banner_with(golden.BANNER, reference.values()), "known_limitation": answerreport.LIMITATION,
        "figures": found.figures, "passes": found.passes,
        "fingerprint": {"role": record.role, "model_requested": record.model_requested,
                        "model_returned": record.model_returned, "prompt_version": record.prompt_version,
                        "prompt_sha256": record.prompt_sha256, "effort": record.effort, "verdict": record.verdict},
        "natural": {"sentences": len(reference), "by_label": _tally(r.label.label for r in reference.values()),
                    "labeler": sorted({r.labeler for r in reference.values()}),
                    "left_out_unsettled": [list(u) for u in left],
                    "left_out_why": LEFT_OUT_MODEL if model else LEFT_OUT_DEFERRED},
        "perturbations": {"n": len(made), "by_kind": _tally(p.kind for p in made), "seed": COMPETENCE_SEED,
                          "first_40": "the labelers' competence check of pass 1"},
        "sessions": [{k: s[k] for k in ("what", "effort", "returned")} | {"run_id": run_id}
                     for run_id, s in sorted(sessions.items()) if s["what"].startswith("calibrate")],
    }  # fmt: skip


def _tally(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


def _write_report(path: Path, report: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# ---- the judge on the runs (§10.10 "The confirmed-flag estimator") --------------------------------------------------


def judge_steps(run: str, answers: Sequence[Answer]) -> list[tuple[str, list[Answer]]]:
    """The plan's step for each of a run's answers still to judge: R1's Asks and summaries apart, R2's and R3's
    Asks."""
    if run.endswith("-r1"):
        return [("judge R1's other answers", [a for a in answers if not a.summary]),
                ("judge R1's other summaries", [a for a in answers if a.summary])]  # fmt: skip
    return [("judge R2 and R3", list(answers))]


def _judge_run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Terra: M3.9's run
    """Terra screens every served sentence of a run (``--work``) that its calibration did not: a calibrated judge
    only (``open_session`` refuses one without a passing record)."""
    work = Work(args, clock)
    run = work.read("run")
    calibrated = set(_judged(work, "judge-cal")[1]) if run["run_id"].endswith("-r1") else set()
    answers = [a for a in answers_of(work.read("turns"), run_items_of()) if a.item_id not in calibrated]
    return judge_answers(work, run["run_id"], judge_steps(run["run_id"], answers))


def judge_answers(
    work: Work, run_id: str, steps: Sequence[tuple[str, Sequence[Answer]]]
) -> int:  # pragma: no cover -- Terra: M3.9's and R6's runs
    """Terra on each step's answers, a session a step and a watermark (S1's, or its copy's for GA-X); 1 until the judge
    has read every answer of the steps."""
    answers = [a for _, chosen in steps for a in chosen]
    if (resumed := resume(work, steps, labels.JUDGE, name=JUDGE_FILE)) is not None:
        _note_judge(work, *resumed)
    views, ga_x = _views(work, answers)
    for what, chosen in steps:
        for mine, watermark in (
            ([a for a in chosen if not is_ga_x(a)], None),
            ([a for a in chosen if is_ga_x(a)], ga_x),
        ):
            if mine:  # a session reads one watermark: S1's, or its copy's for GA-X
                _judge(work, what, mine, views, name=JUDGE_FILE, calibrating=False,
                       hidden=(run_id, load_llm().model), watermark=watermark)  # fmt: skip
    found, complete = _judged(work)
    print(f"{run_id}: the judge read {len([a for a in answers if a.item_id in complete])} of {len(answers)} answers; "
          f"{sum(x.label in labels.BAD for x in found.values())} of {len(found)} sentences flagged")  # fmt: skip
    return 0 if all(a.item_id in complete for a in answers) else 1


FLAGS_MOST: Final = 30  # ADR-057 decision 7: past 30 flagged answers a labeler, the operator is asked


def flagged(answers: Sequence[Answer], judge: Mapping[Unit, Label], complete: Collection[str]) -> list[Answer]:
    """The answers with a sentence the judge flagged that the labeler has not labelled whole (§10.10: both labelers
    label every flag; a labeler labels the whole answer a flag is in, ADR-057 decision 7)."""
    items = {item for (item, _n), label in judge.items() if label.label in labels.BAD}
    return [a for a in answers if a.item_id in items and a.item_id not in complete]


def _flags(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Sol, Astra: M3.9's run
    """One labeler (``--role``) on the answers Terra flagged in a run (``--work``), GA-X's in a session of their own."""
    return label_flags(Work(args, clock), run_items_of())


def label_flags(work: Work, items: Sequence[Mapping[str, Any]]) -> int:  # pragma: no cover -- Sol, Astra
    """One labeler (``--role``) on the answers of ``items`` that Terra flagged, GA-X's in a session of their own."""
    args = work.args
    run = work.read("run")
    judge, judged = _judged(work)
    answers = answers_of(work.read("turns"), items)
    if (resumed := resume(work, [(answerpass.FLAGS_STEP, answers)], args.role, name="labels")) is not None:
        passone._note(work, args.role, resumed[1])
    found, complete = passone._labelled(work, args.role)
    unjudged = [a.item_id for a in answers if a.item_id not in judged and a.item_id not in complete]
    if unjudged:
        raise SystemExit(
            f"{run['run_id']}: the judge has not read {len(unjudged)} answer(s): run `answers judge` first"
        )
    todo = flagged(answers, judge, complete)
    if len(todo) > FLAGS_MOST:
        raise SystemExit(
            f"{run['run_id']}: {len(todo)} flagged answers for {args.role}, past {FLAGS_MOST}: ask the operator"
        )
    views, ga_x = _views(work, todo)
    for mine, watermark in (
        ([a for a in todo if not is_ga_x(a)], work.pins[1]),
        ([a for a in todo if is_ga_x(a)], ga_x),
    ):
        if not mine:
            continue
        session = work.session(answerpass.FLAGS_STEP, args.role, len(mine), labels.prompt_of(args.role),
                               schema_name="labels", schema=labels.ANSWER_SCHEMA, watermark=watermark,
                               journal=journal_of(work, "labels", args.role))  # fmt: skip
        got, whole = labels.label_all(session, mine, views, seed=args.seed, hidden=(run["run_id"], load_llm().model))
        found, complete = found | got, complete | whole
        labels.write_labels(work.dir / f"labels-{args.role}.json", found, complete)
        passone._used(session)
        passone._note(work, args.role, session)
    left = flagged(answers, judge, complete)
    print(f"{run['run_id']}: {args.role} labelled {len(todo) - len(left)} of {len(todo)} flagged answers")
    return 0 if not left else 1


def is_ga_x(answer: Answer) -> bool:
    return answer.item_id.startswith("ga-x-")


def _views(work: passone.Work, answers: Sequence[Answer]) -> tuple[dict[UUID, Any], int | None]:
    """The cited documents' views, read where the run read them (GA-X's in S1's copy), and the copy's watermark."""
    found = passone._cited(work, [a for a in answers if not is_ga_x(a)])
    ga_x = [a for a in answers if is_ga_x(a)]
    if not ga_x:
        return found, None
    dsn = psycopg.conninfo.make_conninfo(work.args.dsn, dbname=GA_X_DATABASE)
    with psycopg.connect(dsn, autocommit=True, options="-c default_transaction_read_only=on") as conn:
        ids = list(dict.fromkeys(i for a in ga_x for i in a.cited))
        [seq] = conn.execute("SELECT seq FROM ingest_clock").fetchone() or (0,)
        found |= read_views(conn, ids, int(seq), Purpose.ANSWER_LABEL)
    return found, int(seq)


# ---- the commands ----------------------------------------------------------------------------------------------------

RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {
    "r1": _r1, "pin2": _pin, "r23": _r23, "ga-x-db": _ga_x_database, "ga-x": _ga_x, "calibrate": _calibrate,
    "judge": _judge_run, "flags": _flags,
}  # fmt: skip
_HELP: Final = {
    "r1": "the rest of R1 (paid)", "pin2": "R2's or R3's run.json (no vendor)", "r23": "R2 or R3 by Batch (paid)",
    "ga-x-db": "S1's copy with GA-X's documents (Voyage, outside Q-27)", "ga-x": "GA-X in a run (paid)",
    "calibrate": "the judge's calibration (paid)", "judge": "the judge on a run's other answers (paid)",
    "flags": "a labeler on the answers the judge flagged (paid)",
}  # fmt: skip


def add_commands(steps: Any) -> None:
    """Pass 2's steps beside pass 1's."""
    for name in RUN_STEPS:
        step = steps.add_parser(name, help=_HELP[name])
        step.add_argument("--work", type=Path, required=True, help="the pass's files, outside git")
        step.add_argument("--dsn", required=True, help="S1 as es_owner")
        step.add_argument("--dsn-api", required=True, help="S1 as es_api")
        step.add_argument("--post-dsn", required=True, help="the post-snapshot database as es_owner")
        step.add_argument("--env-file", type=Path, required=True, help="the operator's evaluation environment file")
        step.add_argument("--manifest", type=Path, default=commands.MANIFEST)
        step.add_argument("--seed", type=int, default=20261221)
        step.add_argument("--limit", type=int, default=None, help="send only the first items of the step")
        if name == "r1":
            step.add_argument("--streamed", action="store_true", help="the ten streamed Asks")
        if name in ("flags",):
            step.add_argument("--role", required=True, choices=LABELERS)
