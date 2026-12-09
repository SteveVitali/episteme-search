"""M1.8b's tools on Postgres, with canaries (spec Part 10 §10.7 "Drafting", §10.8 "Pools and grades", "Reference
labeling", §10.9 "BM25 gap"; REQ-D3-06, REQ-F3-09, REQ-F3-19; M1.8b AC-3, AC-4, AC-5).

A pool built from the read model keeps a denied document out of every judge payload; reference packets hold documents
only (no run, rank, score or judge data) and live outside git; the label loop refuses a missing marker and an Anthropic
key, resumes, stops and limits; the import records model, effort and packet hash and refuses what it cannot vouch for;
drafting reads views through the audit and the BM25 baseline reads the product's own lexemes. Synthetic text (I-6);
fakes only: no network, no real vendor client, no ``claude`` process (AC-5).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from es_eval import bm25, cli, drafting, reference, spend, vendors
from es_eval.audit import AuthoredItem, DocumentView, Purpose, read_documents, relevance_payload
from es_eval.drafting import DRAFT_SCHEMAS, Anchor, draft, kept_items, review_packets
from es_eval.fakes import FakeOpenAI
from es_eval.fingerprint import CalibrationBook, JudgeKey, Prompt
from es_eval.judges import ROLES, open_session
from es_eval.pools import RUNS, UNCOLLAPSED, build_pool, grades_with_copies, judge_calls, read_members
from es_eval.reference import LabelRefusedError, Query
from es_eval.spend import PlannedCall, SpendLedger

from es.clock import FakeClock
from es.ops.copy_cache import CacheInsideRepositoryError
from tests.db.search_rows import Doc, outlet, store
from tests.support.database import Database
from tests.support.eval_record import write_passing_record

type Conn = psycopg.Connection[Any]

ALLOWED = "evtoolallow1"
TEASER = "evtoolteaser2"
DENIED = "evtooldeny3"
COPY = "evtoolcopy4"
FILLER = "The council met on Tuesday and spoke with residents for about an hour about the bridge."
REL = Prompt("rel-1", "Grade each document 0 to 3 for the query.")
REF = Prompt("ref-1", "Grade each document 0 to 3 for the query and its narrative.")
DRAFT = Prompt("draft-1", "Draft one query this document answers.")
REVIEW = Prompt("review-1", "Accept, edit or reject the draft.")
CLOCK = FakeClock(datetime(2026, 9, 25, 12, tzinfo=UTC))
REPO = Path(__file__).resolve().parents[2]
OK = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
QUERY = Query("gst-001", "river bridge repairs", "Relevant: a report on the bridge repairs before the as-of date.")


def _corpus(conn: Conn) -> tuple[dict[str, UUID], dict[UUID, str], int]:
    """An allowed full text, a teaser-only document, a denied document and a copy of the allowed one in its group."""
    when = conn.execute("SELECT now() - interval '2 days'").fetchone()
    assert when is not None
    source = outlet(conn, "river.example")
    names = ("allow", "teaser", "deny", "copy")
    ids = dict(zip(names, store(conn, source, [
        Doc(f"Bridge repairs {ALLOWED}", when[0], f"{ALLOWED} {FILLER}", f"Repairs {ALLOWED}",
            url_key="river.example/allow"),
        Doc(f"Bridge closure {TEASER}", when[0], None, f"Teaser {TEASER}", url_key="river.example/teaser"),
        Doc(f"Bridge budget {DENIED}", when[0], f"{DENIED} {FILLER}", f"Budget {DENIED}", ai_input="deny",
            url_key="river.example/deny"),
        Doc(f"Bridge repairs {COPY}", when[0], f"{COPY} {FILLER}", f"Repairs {COPY}", url_key="wire.example/copy"),
    ]), strict=True))  # fmt: skip
    pair = [ids["allow"], ids["copy"]]
    with conn.transaction():  # the copy joins the allowed document's group, its search rows synced (§3.5.1)
        group = conn.execute(
            "INSERT INTO syndication_groups (group_id, canonical_document_id, member_count) "
            "VALUES (uuidv7(), %s, 2) RETURNING group_id",
            [ids["allow"]],
        ).fetchone()
        assert group is not None
        conn.execute("UPDATE documents SET syndication_group_id = %s WHERE document_id = ANY (%s)", [group[0], pair])
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [pair])
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    keys = {doc: key for doc, key in conn.execute(
        "SELECT document_id, url_key FROM listable_documents WHERE document_id = ANY (%s)", [list(ids.values())]
    ).fetchall()}  # fmt: skip
    return ids, keys, int(row[0])


def _session(
    tmp_path: Path, role: str, prompt: Prompt, schema: Mapping[str, Any], *, fake: FakeOpenAI, n: int, watermark: int
) -> Any:
    the_role = ROLES[role]
    book = CalibrationBook(tmp_path / "calibration.jsonl")
    if the_role.calibrated:
        book.append(CLOCK, JudgeKey.of(role, the_role.model, prompt, the_role.efforts[0]),
                    model_returned=the_role.model, verdict="pass", run_id="cal")  # fmt: skip
    record = write_passing_record(tmp_path)
    return open_session(
        run_id=f"tools-{role}", role=role, prompt=prompt, schema_name="out", schema=schema,
        plan=PlannedCall("2", the_role.provider, the_role.model, 4_000, 400, count=n, batch=False),
        connect=lambda: fake, watermark=watermark, record=vendors.load_record(record),
        book=book, ledger=SpendLedger(tmp_path / "ledger.jsonl"), prices=spend.read_prices(record), clock=CLOCK,
    )  # fmt: skip


# ---- AC-3: the pool from the read model; the deny canary never reaches a judge ------------------------------------


def test_a_pool_from_the_read_model_never_sends_the_denied_document(conn: Conn, tmp_path: Path) -> None:
    ids, keys, watermark = _corpus(conn)
    members = read_members(conn, list(keys.values()))
    assert members["river.example/deny"].denied and not members["river.example/allow"].denied
    assert members["wire.example/copy"].group == members["river.example/allow"].group == "river.example/allow"
    ranked = ["river.example/deny", "river.example/allow", "wire.example/copy", "river.example/teaser"]
    pool = build_pool("gst-001", {**dict.fromkeys(RUNS, ranked), UNCOLLAPSED: ranked}, members)
    assert pool.judge == ["river.example/allow", "river.example/teaser"]
    assert pool.copies == {"wire.example/copy": "river.example/allow"} and pool.denied == {"river.example/deny"}

    by_key = {key: doc for doc, key in keys.items()}
    fake = FakeOpenAI(returned="gpt-6-luna", answer=lambda _r: {"ok": True})
    calls = judge_calls(pool.judge, seed=3)
    session = _session(tmp_path, "relevance", REL, OK, fake=fake, n=len(calls), watermark=watermark)
    for call in calls:
        views = read_documents(conn, [by_key[key] for key in call], watermark, Purpose.RELEVANCE)
        session.judge(relevance_payload(REL, AuthoredItem(QUERY.item_id, QUERY.text), list(views.values()),
                                        forbidden=[DENIED]))  # fmt: skip
    assert fake.requests and fake.saw(ALLOWED) and fake.saw(TEASER)  # the positive controls
    assert not fake.saw(DENIED) and not fake.saw(COPY)  # denied: never sent; the copy inherits, unsent
    grades = grades_with_copies(pool, {"river.example/allow": 3, "river.example/teaser": 1})
    assert grades == {"river.example/allow": 3, "river.example/teaser": 1, "wire.example/copy": 3}
    # Even a denied document handed to the reader directly is not read for any purpose.
    assert read_documents(conn, [ids["deny"]], watermark, Purpose.RELEVANCE) == {}


# ---- AC-4: reference packets, the label loop, the import ----------------------------------------------------------


def _views(conn: Conn, ids: Mapping[str, UUID], watermark: int, names: Sequence[str]) -> list[DocumentView]:
    return list(read_documents(conn, [ids[n] for n in names], watermark, Purpose.RELEVANCE).values())


def _export(conn: Conn, out: Path) -> tuple[dict[str, str], dict[UUID, str]]:
    ids, keys, watermark = _corpus(conn)
    views = _views(conn, ids, watermark, ["allow", "teaser", "deny", "copy"])
    return reference.export([(QUERY, views, keys)], REF, out, seed=5, forbidden=[DENIED]), keys


def test_a_packet_holds_documents_only_and_no_denied_text(conn: Conn, tmp_path: Path) -> None:
    """The packet-leak test: no run name, rank, score or judge data; the denied canary absent."""
    written, keys = _export(conn, tmp_path / "packets")
    [(packet_id, digest)] = written.items()
    path = tmp_path / "packets" / f"{packet_id}.json"
    packet = json.loads(path.read_text(encoding="utf-8"))
    assert set(packet) == reference.PACKET_FIELDS and packet["query_ids"] == ["gst-001"] and packet_id == "ref-001"
    assert all(set(doc) == {"document_id", "url_key", "query_id"} for doc in packet["documents"])
    assert {doc["url_key"] for doc in packet["documents"]} == {
        "river.example/allow", "river.example/teaser", "wire.example/copy"
    }  # fmt: skip
    raw = path.read_text(encoding="utf-8")
    assert DENIED not in raw and ALLOWED in raw and TEASER in raw
    for word in ("rank", "score", "lexical", "hybrid", "dense", "production", "judge", "luna", "run_id"):
        assert word not in raw.lower(), word
    assert packet["json_schema"] == reference.grade_schema([d["document_id"] for d in packet["documents"]])
    assert digest == reference._sha256(path)  # the recorded hash is the file's
    assert reference.export([(QUERY, [], keys)], REF, tmp_path / "other", seed=5) == {}  # no document: no packet


def test_packets_hold_ten_pairs_across_queries_and_never_a_document_twice(conn: Conn, tmp_path: Path) -> None:
    """§10.8: packets of 10 (720 pairs make 72); two queries sharing documents never put one twice in a packet."""
    when = conn.execute("SELECT now() - interval '1 day'").fetchone()
    assert when is not None
    source = outlet(conn, "many.example")
    docs = store(conn, source, [Doc(f"Story {i}", when[0], f"Body {i} {FILLER}", f"Note {i}",
                                    url_key=f"many.example/{i}") for i in range(19)])  # fmt: skip
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    views = read_documents(conn, docs, int(row[0]), Purpose.RELEVANCE)
    keys = {doc: f"many.example/{i}" for i, doc in enumerate(docs)}
    first, second = Query("gst-001", "story one", "n"), Query("gst-002", "story two", "n")
    batches = [(first, [views[d] for d in docs[:12]]), (second, [views[d] for d in docs[7:]])]  # 5 shared
    written = reference.export([(q, v, keys) for q, v in batches], REF, tmp_path / "p", seed=2, prefix="retest")
    packets = [json.loads((tmp_path / "p" / f"{pid}.json").read_text(encoding="utf-8")) for pid in sorted(written)]
    assert sorted(written) == ["retest-001", "retest-002", "retest-003"]
    assert [len(p["documents"]) for p in packets] == [10, 10, 4]
    for packet in packets:
        ids = [d["document_id"] for d in packet["documents"]]
        assert len(ids) == len(set(ids))
        for query_id in packet["query_ids"]:
            assert f"[{query_id}]" in packet["input"] or query_id in packet["input"]
    pairs = sorted((d["query_id"], d["url_key"]) for p in packets for d in p["documents"])
    assert len(pairs) == 24 and len(set(pairs)) == 24  # every pair once


def test_packets_are_refused_inside_a_git_tree(conn: Conn) -> None:
    with pytest.raises(CacheInsideRepositoryError, match="packets hold article text"):
        _export(conn, REPO / "build" / "packets-test")


def _marker(path: Path, setting: str = "off", day: str = "2026-09-20") -> Path:
    path.write_text(f"# HUMAN-H5\n\n- Model-improvement setting: `{setting}`\n- Recorded on: `{day}`\n",
                    encoding="utf-8")  # fmt: skip
    return path


def _session_output(document_ids: Sequence[str], *, models: Sequence[str] = ("claude-opus-5-5",),
                    grade: int = 2) -> str:  # fmt: skip
    return json.dumps({
        "type": "result", "subtype": "success", "is_error": False,
        "structured_output": {"grades": [{"document_id": d, "grade": grade} for d in document_ids]},
        "modelUsage": {m: {"inputTokens": 1} for m in models},
    })  # fmt: skip


class Runner:
    """A fake ``claude`` session: records each command, prompt and environment; answers every document."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str, dict[str, str]]] = []

    def __call__(self, command: Sequence[str], prompt: str, environment: Mapping[str, str]) -> str:
        self.calls.append((list(command), prompt, dict(environment)))
        schema = json.loads(command[command.index("--json-schema") + 1])
        return _session_output(schema["properties"]["grades"]["items"]["properties"]["document_id"]["enum"])


def _packets(tmp_path: Path, n: int) -> Path:
    """``n`` single-document packets (synthetic, written by hand in the export's shape)."""
    directory = tmp_path / "packets"
    directory.mkdir()
    for i in range(1, n + 1):
        doc = str(uuid4())
        packet = {
            "schema": reference.PACKET_SCHEMA, "packet_id": f"gst-{i:03d}-01", "query_ids": [f"gst-{i:03d}"],
            "prompt_version": REF.version, "prompt_sha256": REF.sha256, "instructions": REF.text,
            "input": f"Query: synthetic {i}",
            "documents": [{"document_id": doc, "url_key": f"river.example/{i}", "query_id": f"gst-{i:03d}"}],
            "json_schema": reference.grade_schema([doc]),
        }  # fmt: skip
        (directory / f"gst-{i:03d}-01.json").write_text(json.dumps(packet, sort_keys=True), encoding="utf-8")
    return directory


def test_the_label_loop_refuses_a_missing_marker_and_an_anthropic_key(tmp_path: Path) -> None:
    packets, results, runner = _packets(tmp_path, 1), tmp_path / "results", Runner()
    env = {"HOME": "/home/operator", "PATH": "/usr/bin"}
    for marker in (tmp_path / "absent.md", _marker(tmp_path / "unset.md", setting="on"),
                   _marker(tmp_path / "late.md", day="2026-09-26")):  # fmt: skip
        with pytest.raises(LabelRefusedError, match="refused"):
            reference.label(packets, results, marker=marker, environment=env, runner=runner, clock=CLOCK)
    marker = _marker(tmp_path / "h5.md")
    for leaked in ({"ANTHROPIC_API_KEY": "x"}, {"anthropic_auth_token": "x"}, {"OTHER": "sk-ant-api03-abcdefghijk"}):
        with pytest.raises(LabelRefusedError, match="holds an Anthropic key"):
            reference.label(packets, results, marker=marker, environment={**env, **leaked}, runner=runner,
                            clock=CLOCK)  # fmt: skip
    assert runner.calls == [] and not results.exists()  # refused before the first packet


def test_the_session_environment_is_built_not_inherited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-planted-in-the-shell")
    built = reference.session_environment()
    assert set(built) == {"HOME", "USER", "LANG", "PATH"}
    reference.check_environment(built)  # the shell's key never reaches a session


def test_the_label_loop_resumes_stops_and_limits(tmp_path: Path) -> None:
    packets, results, runner, marker = _packets(tmp_path, 4), tmp_path / "results", Runner(), _marker(tmp_path / "m")
    env = {"HOME": "/home/operator", "PATH": "/usr/bin"}
    first = reference.label(packets, results, marker=marker, environment=env, runner=runner, limit=1, clock=CLOCK)
    assert (first.labelled, first.skipped, first.stopped) == (["gst-001-01"], [], True)
    command, prompt, used = runner.calls[0]
    assert command[:8] == ["claude", "-p", "--model", "claude-opus-5-5", "--effort", "xhigh", "--output-format", "json"]
    assert command[-3:] == ["--tools", "", "--no-session-persistence"] and used == env
    assert prompt.startswith(REF.text) and "Query: synthetic 1" in prompt
    (results / reference.STOP_FILE).touch()
    stopped = reference.label(packets, results, marker=marker, environment=env, runner=runner, clock=CLOCK)
    assert (stopped.labelled, stopped.skipped, stopped.stopped) == ([], ["gst-001-01"], True)
    (results / reference.STOP_FILE).unlink()
    rest = reference.label(packets, results, marker=marker, environment=env, runner=runner, clock=CLOCK)
    assert rest.labelled == ["gst-002-01", "gst-003-01", "gst-004-01"] and not rest.stopped
    assert len(runner.calls) == 4 and not list(results.glob("*.part"))  # one session a packet, each written whole
    saved = json.loads((results / "gst-002-01.json").read_text(encoding="utf-8"))
    assert saved["labelled_at"] == "2026-09-25T12:00:00Z" and saved["model_requested"] == "claude-opus-5-5"


def test_the_import_records_model_effort_and_packet_hash(tmp_path: Path) -> None:
    packets, results, marker = _packets(tmp_path, 2), tmp_path / "results", _marker(tmp_path / "m")
    reference.label(packets, results, marker=marker, environment={}, runner=Runner(), clock=CLOCK)
    labels, records = reference.import_results(packets, results)
    assert [(lab.query_id, lab.url_key, lab.grade) for lab in labels] == [
        ("gst-001", "river.example/1", 2), ("gst-002", "river.example/2", 2),
    ]  # fmt: skip
    assert {lab.labeler for lab in labels} == {"reference:claude-opus-5.5-xhigh@ref-1"}
    first = records[0]
    assert (first.packet_id, first.model, first.effort, first.items) == ("gst-001-01", "claude-opus-5-5", "xhigh", 1)
    assert first.packet_sha256 == reference._sha256(packets / "gst-001-01.json")
    reference.write_records(tmp_path / "record.jsonl", records)
    line = json.loads((tmp_path / "record.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert set(line) == {"packet_id", "packet_sha256", "model", "effort", "labelled_at", "items"}


def _tamper(results: Path, name: str, change: Any) -> None:
    path = results / name
    result = json.loads(path.read_text(encoding="utf-8"))
    change(result)
    path.write_text(json.dumps(result), encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r["session"]["structured_output"]["grades"][0].update(grade=4), "not valid under"),
        (lambda r: r["session"]["structured_output"]["grades"].append(
            dict(r["session"]["structured_output"]["grades"][0])), "not valid under"),
        (lambda r: r["session"].update(is_error=True), "ended in an error"),
        (lambda r: r["session"].update(modelUsage={"claude-opus-5-5": {}, "claude-haiku-5-5": {}}), "2 models"),
        (lambda r: r.update(packet_sha256="0" * 64), "missing or changed"),
    ],
)  # fmt: skip
def test_the_import_refuses_what_it_cannot_vouch_for(tmp_path: Path, change: Any, message: str) -> None:
    packets, results, marker = _packets(tmp_path, 1), tmp_path / "results", _marker(tmp_path / "m")
    reference.label(packets, results, marker=marker, environment={}, runner=Runner(), clock=CLOCK)
    _tamper(results, "gst-001-01.json", change)
    with pytest.raises(LabelRefusedError, match=message):
        reference.import_results(packets, results)


def test_a_session_answering_in_result_text_is_read_too(tmp_path: Path) -> None:
    packets, results, marker = _packets(tmp_path, 1), tmp_path / "results", _marker(tmp_path / "m")
    reference.label(packets, results, marker=marker, environment={}, runner=Runner(), clock=CLOCK)

    def as_text(result: dict[str, Any]) -> None:
        result["session"]["result"] = json.dumps(result["session"].pop("structured_output"))

    _tamper(results, "gst-001-01.json", as_text)
    assert [lab.grade for lab in reference.import_results(packets, results)[0]] == [2]


# ---- AC-4: drafting through the audit -----------------------------------------------------------------------------


def test_drafts_and_review_packets_carry_only_audited_eligible_text(conn: Conn, tmp_path: Path) -> None:
    ids, _keys, watermark = _corpus(conn)
    views = read_documents(conn, list(ids.values()), watermark, Purpose.DRAFTING)
    assert set(views) == {ids["allow"], ids["copy"]}  # teaser and denied text: never drafting inputs
    anchor = Anchor("river.example/allow", "river.example", "local", 3, "topic:infrastructure")
    output = {"query": "river bridge repairs", "narrative": "Relevant: the repairs.", "as_of": "2026-09-24",
              "style": "keyword", "tags": ["local"]}  # fmt: skip
    fake = FakeOpenAI(returned="gpt-6-luna", answer=lambda _r: output)
    session = _session(tmp_path, "drafting", DRAFT, DRAFT_SCHEMAS["GS-T"], fake=fake, n=1, watermark=watermark)
    drafts = draft(session, "GS-T", [(anchor, "dev", views[ids["allow"]])], style="keyword", forbidden=[DENIED])
    did = drafting.draft_id("GS-T", anchor)
    assert [(d.draft_id, d.split, d.labeler) for d in drafts] == [(did, "dev", "judge:gpt-6-luna@draft-1")]
    other = _session(tmp_path, "drafting", DRAFT, DRAFT_SCHEMAS["GS-T"], fake=fake, n=1, watermark=watermark)
    assert draft(other, "GS-T", [(anchor, "dev", views[ids["allow"]])], style="question") == []  # off-plan: dropped
    assert fake.saw(ALLOWED) and not fake.saw(DENIED) and not fake.saw(TEASER)
    with pytest.raises(ValueError, match="drafting schema"):
        draft(
            _session(tmp_path, "drafting", DRAFT, DRAFT_SCHEMAS["GA"], fake=fake, n=1, watermark=watermark), "GS-T", []
        )

    by_key = {"river.example/allow": views[ids["allow"]]}
    [packet_path] = review_packets(drafts, by_key, REVIEW, directory=tmp_path / "review", forbidden=[DENIED])
    assert isinstance(packet_path, Path)
    packet = json.loads(packet_path.read_text(encoding="utf-8"))
    assert packet["drafts"] == [did] and ALLOWED in packet["input"] and "river bridge repairs" in packet["input"]

    # The reviews come back through the label loop and their own import.
    review = {"draft_id": did, "verdict": "edit", "text": "river bridge repair schedule", "narrative": "Edited."}
    answer = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "modelUsage": {"claude-opus-5-5": {}},
            "structured_output": {"reviews": [review]},
        }
    )
    marker = _marker(tmp_path / "m")
    reference.label(tmp_path / "review", tmp_path / "reviewed", marker=marker, environment={},
                    runner=lambda *_a: answer, clock=CLOCK)  # fmt: skip
    reviews, records = reference.import_reviews(tmp_path / "review", tmp_path / "reviewed")
    assert reviews == {did: review} and records[0].items == 1 and records[0].model == "claude-opus-5-5"
    with pytest.raises(LabelRefusedError, match="not a reference packet"):
        reference.import_results(tmp_path / "review", tmp_path / "reviewed")
    with pytest.raises(ValueError, match="written to a directory"):
        review_packets(drafts, by_key, REVIEW)
    many = [drafting.Draft(f"gs-t-d{i:03d}", "GS-T", anchor, "dev", output, "judge:gpt-6-luna@draft-1")
            for i in range(192)]  # fmt: skip
    batched = review_packets(many, by_key, REVIEW, directory=tmp_path / "many")
    held = [json.loads(Path(str(p)).read_text(encoding="utf-8"))["drafts"] for p in batched]
    assert len(batched) == 10 and sorted(i for ids in held for i in ids) == sorted(
        d.draft_id for d in many
    )  # §10.8: 10 packets
    ga = [drafting.Draft("ga-d001", "GA", anchor, "test", {"question": "What was repaired?", "narrative": "n"},
                         "judge:gpt-6-luna@draft-1")]  # fmt: skip
    [payload] = review_packets(ga, by_key, REVIEW)
    assert not isinstance(payload, Path) and payload.purpose is Purpose.ANSWER_LABEL and ALLOWED in payload.text
    with pytest.raises(ValueError, match="one reviewer"):
        review_packets([*drafts, *ga], by_key, REVIEW, directory=tmp_path / "review")

    items = kept_items(drafts, reviews, date(2026, 9, 1), "2026-09-25T12:00:00Z")
    assert items[0]["text"] == "river bridge repair schedule" and items[0]["anchor_date"] == "2026-09-03"
    assert items[0]["tags"] == ["local", "style:keyword", "topic:infrastructure"]


# ---- the BM25 baseline over the product's lexemes -----------------------------------------------------------------


def test_the_baseline_reads_listable_lexemes_at_the_watermark(conn: Conn) -> None:
    _ids, _keys, watermark = _corpus(conn)
    keys, corpus = bm25.read_corpus(conn, watermark)
    assert keys == ["river.example/allow", "river.example/deny", "river.example/teaser", "wire.example/copy"]
    allow = corpus[0]
    assert "bridg" in allow and ALLOWED in allow and "the" not in allow  # stemmed, stop words gone
    assert allow.count("bridg") == 2  # title and body: a lexeme repeats as often as it occurs
    assert bm25.query_tokens(conn, "Bridges repaired") == ["bridg", "repair"]
    seen: list[Any] = []

    def engine(docs: list[list[str]], queries: list[list[str]], k: int) -> list[list[int]]:
        seen.append((docs, queries, k))
        return [[3, 0], []]

    ranked = bm25.run(conn, {"q2": "nothing", "q1": "bridge"}, watermark, engine=engine)
    assert ranked == {"q1": ["wire.example/copy", "river.example/allow"], "q2": []}
    assert seen[0][1] == [["bridg"], ["noth"]] and seen[0][2] == 100  # queries in id order, depth 100
    assert bm25.run(conn, {"q1": "bridge"}, 0, engine=engine) == {"q1": []}  # before the corpus: empty


@pytest.mark.skipif(importlib.util.find_spec("bm25s") is None, reason="bm25s is the eval extra")
def test_bm25s_ranks_by_lucene_bm25(conn: Conn) -> None:  # pragma: no cover -- runs where the extra is installed
    _ids, _keys, watermark = _corpus(conn)
    ranked = bm25.run(conn, {"q": f"{TEASER} bridge"}, watermark)
    assert ranked["q"][0] == "river.example/teaser"


def test_the_export_command_reads_the_pool_through_the_audit(db: Database, conn: Conn, tmp_path: Path) -> None:
    _ids, _keys, watermark = _corpus(conn)
    item = {"item_id": "gst-001", "text": QUERY.text, "narrative": QUERY.narrative}
    gold = tmp_path / "gs-t.jsonl"
    gold.write_text(json.dumps({"kind": "header"}) + "\n" + json.dumps(item) + "\n", encoding="utf-8")
    pool = tmp_path / "pool.json"
    pool.write_text(json.dumps({"gst-001": ["river.example/allow", "river.example/deny", "river.example/teaser"]}))
    prompt = tmp_path / "ref.txt"
    prompt.write_text(REF.text, encoding="utf-8")
    out = tmp_path / "packets"
    command = ["export", "--dsn", db.dsn, "--golden", str(gold), "--pool", str(pool), "--watermark", str(watermark),
               "--prompt", str(prompt), "--prompt-version", "ref-1", "--seed", "5", "--out", str(out)]  # fmt: skip
    assert cli.main(command) == 0
    [packet] = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob("*.json")]
    assert sorted(d["url_key"] for d in packet["documents"]) == ["river.example/allow", "river.example/teaser"]
    assert DENIED not in json.dumps(packet) and packet["prompt_version"] == "ref-1"


def _two_document_packet(tmp_path: Path) -> tuple[Path, str, str]:
    packets = tmp_path / "packets"
    packets.mkdir()
    a, b = str(uuid4()), str(uuid4())
    packet = {
        "schema": reference.PACKET_SCHEMA, "packet_id": "gst-001-01", "query_ids": ["gst-001"],
        "prompt_version": "ref-1", "prompt_sha256": REF.sha256, "instructions": REF.text, "input": "Query: synthetic",
        "documents": [{"document_id": d, "url_key": f"river.example/{n}", "query_id": "gst-001"}
                      for n, d in enumerate((a, b))],
        "json_schema": reference.grade_schema([a, b]),
    }  # fmt: skip
    (packets / "gst-001-01.json").write_text(json.dumps(packet), encoding="utf-8")
    return packets, a, b


def test_a_failed_session_is_kept_aside_and_runs_again(tmp_path: Path) -> None:
    """A session that grades one document twice (the schema allows it) or errs is not a finished packet."""
    (packets, a, b), results, marker = _two_document_packet(tmp_path), tmp_path / "results", _marker(tmp_path / "m")
    for answer in (_session_output([a, a]), _session_output([a, b], models=("claude-sonnet-5-5",)), "not json"):
        run = reference.label(packets, results, marker=marker, environment={}, runner=lambda *_a, out=answer: out,
                              clock=CLOCK)  # fmt: skip
        assert (run.labelled, run.failed) == ([], ["gst-001-01"])
        assert (results / "gst-001-01.err").exists() and not (results / "gst-001-01.json").exists()
    run = reference.label(packets, results, marker=marker, environment={}, runner=lambda *_a: _session_output([a, b]),
                          clock=CLOCK)  # fmt: skip
    assert run.labelled == ["gst-001-01"] and len(reference.import_results(packets, results)[0]) == 2


def test_a_session_that_exits_non_zero_is_kept_aside_with_its_stderr_and_stops_the_loop(tmp_path: Path) -> None:
    """HUMAN-H5's first attempt (2026-12-09): a session that exits non-zero (a usage limit) once ended the loop with a
    traceback and lost its stderr; now its exit and stderr go to ``<packet>.err``, the loop stops, a rerun resumes."""
    packets, results, marker, runner = _packets(tmp_path, 3), tmp_path / "results", _marker(tmp_path / "m"), Runner()
    calls: list[str] = []

    def limited(command: Sequence[str], prompt: str, environment: Mapping[str, str]) -> str:
        calls.append(prompt)
        if len(calls) == 2:
            raise reference.SessionFailedError(1, "You've hit your weekly limit", "")
        return runner(command, prompt, environment)

    run = reference.label(packets, results, marker=marker, environment={}, runner=limited, clock=CLOCK)
    assert (run.labelled, run.failed, run.stopped) == (["gst-001-01"], ["gst-002-01"], True) and len(calls) == 2
    kept = json.loads((results / "gst-002-01.err").read_text(encoding="utf-8"))
    assert (kept["exit"], kept["stderr"]) == (1, "You've hit your weekly limit") and "weekly limit" in str(run.error)
    rerun = reference.label(packets, results, marker=marker, environment={}, runner=runner, clock=CLOCK)
    assert (rerun.labelled, rerun.skipped, rerun.error) == (["gst-002-01", "gst-003-01"], ["gst-001-01"], None)


def test_the_real_session_raises_on_a_non_zero_exit_with_its_stderr() -> None:
    script = "import sys; sys.stderr.write('429 limit'); sys.exit(3)"
    with pytest.raises(reference.SessionFailedError, match="exited 3: 429 limit") as caught:
        reference.run_session([sys.executable, "-c", script], "", {"PATH": os.environ.get("PATH", "")})
    assert caught.value.returncode == 3 and caught.value.stderr == "429 limit"
    assert reference.run_session([sys.executable, "-c", "print('ok')"], "", {}) == "ok\n"


def test_the_import_refuses_a_document_graded_twice_or_another_model(tmp_path: Path) -> None:
    (packets, a, b), results, marker = _two_document_packet(tmp_path), tmp_path / "results", _marker(tmp_path / "m")
    reference.label(packets, results, marker=marker, environment={}, runner=lambda *_a: _session_output([a, b]),
                    clock=CLOCK)  # fmt: skip
    _tamper(results, "gst-001-01.json", lambda r: r["session"]["structured_output"]["grades"][1].update(document_id=a))
    with pytest.raises(LabelRefusedError, match="exactly once"):
        reference.import_results(packets, results)
    _tamper(results, "gst-001-01.json", lambda r: r["session"]["structured_output"]["grades"][1].update(document_id=b))
    _tamper(results, "gst-001-01.json", lambda r: r["session"].update(modelUsage={"claude-haiku-5-5": {}}))
    with pytest.raises(LabelRefusedError, match=r"not Claude Opus 5\.5"):
        reference.import_results(packets, results)
    _tamper(results, "gst-001-01.json", lambda r: r["session"].update(modelUsage={"claude-opus-5-5-20261101": {}}))
    assert reference.import_results(packets, results)[1][0].model == "claude-opus-5-5-20261101"


def test_the_claude_settings_under_the_home_are_checked(tmp_path: Path) -> None:
    packets, marker, home = _packets(tmp_path, 1), _marker(tmp_path / "m"), tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    settings = home / ".claude" / "settings.json"
    for content, message in (({"env": {"ANTHROPIC_API_KEY": "x"}}, "set an Anthropic key"),
                             ({"apiKeyHelper": "/bin/echo"}, "apiKeyHelper")):  # fmt: skip
        settings.write_text(json.dumps(content), encoding="utf-8")
        with pytest.raises(LabelRefusedError, match=message):
            reference.label(packets, tmp_path / "r", marker=marker, environment={"HOME": str(home)}, runner=Runner(),
                            clock=CLOCK)  # fmt: skip
    settings.write_text(json.dumps({"env": {"DISABLE_TELEMETRY": "1"}}), encoding="utf-8")
    assert reference.label(packets, tmp_path / "r", marker=marker, environment={"HOME": str(home)}, runner=Runner(),
                           clock=CLOCK).labelled == ["gst-001-01"]  # fmt: skip


def test_a_retest_runs_at_least_a_day_later() -> None:
    first = [reference.PacketRecord("ref-001", "0" * 64, "claude-opus-5-5", "xhigh", "2026-09-20T10:00:00Z", 10)]
    late = [reference.PacketRecord("retest-001", "1" * 64, "claude-opus-5-5", "xhigh", "2026-09-21T10:00:00Z", 10)]
    early = [reference.PacketRecord("retest-001", "1" * 64, "claude-opus-5-5", "xhigh", "2026-09-21T09:59:59Z", 10)]
    reference.check_retest(first, late)
    with pytest.raises(LabelRefusedError, match="less than a day"):
        reference.check_retest(first, early)
