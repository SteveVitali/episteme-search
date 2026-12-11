"""M1.9's steps on S1 (``es_eval.searcheval``; spec Part 10 §10.6, §10.7; REQ-D3-01, REQ-D3-03; ADR-028).

Anchors are LLM-eligible documents of a local, state or national outlet published inside S1's days, read at the
watermark; their topic comes from the URL's section. Drafts are written as a golden file at stage ``draft`` that the
validator accepts and that pass 2 reads back into the same drafts; drafting writes after every paid call, drops a draft
that copies its anchor and resumes without paying twice. The determinism check runs a query through two pipelines and
fails on a different order, a fallback mode or a moved watermark. Synthetic text (I-6); fakes only.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from es_eval import golden, searcheval, spend, vendors
from es_eval.audit import DEEP_DETAIL_WORDS, Purpose, read_documents
from es_eval.drafting import DRAFT_SCHEMAS, Anchor, Draft, draft_id, kept_items
from es_eval.fakes import FakeOpenAI
from es_eval.fingerprint import Prompt
from es_eval.judges import open_session
from es_eval.spend import PlannedCall, SpendLedger

from es.clock import SYSTEM_CLOCK
from es.search.budget import Stage, VoyageCall, new_call_id
from es.vendors.voyage import MODEL
from tests.db import rows as db_rows
from tests.db.search_rows import Doc, outlet, store
from tests.support.eval_record import write_passing_record
from tests.support.search import as_api, search_services

type Conn = psycopg.Connection[Any]

FILLER = "The council met on Tuesday and spoke with residents for about an hour about the bridge and the river."


@pytest.mark.parametrize(
    ("url_key", "topic"),
    [
        ("river.example/sports/2026/11/12/a-match", "topic:sports"),
        ("river.example/2026/11/12/news/local/a-story", "topic:news"),
        ("river.example/a-story", "topic:none"),
        ("river.example/12/a-story", "topic:none"),
        ("river.example/x/a-story", "topic:none"),  # a one-letter section is no topic
        ("river.example/Local-News/a-story", "topic:local-news"),
        ("river.example/news_/a-story", "topic:none"),
        ("river.example/en/politics/a-story/amp", "topic:politics"),  # language and page-kind segments skipped
        ("river.example/a-story/print", "topic:none"),  # the slug is never the topic
    ],
)
def test_a_topic_is_the_first_worded_section_of_the_url(url_key: str, topic: str) -> None:
    assert searcheval.topic_of(url_key) == topic
    assert golden._TAG.fullmatch(topic)  # a valid tag


def test_s1_days_run_one_to_twenty_one() -> None:
    first = date(2026, 11, 10)
    at = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)
    assert searcheval.s1_day(at, first) == 1
    assert searcheval.s1_day(at + timedelta(days=20, hours=23), first) == 21
    assert searcheval.s1_day(at - timedelta(seconds=1), first) is None
    assert searcheval.s1_day(at + timedelta(days=21), first) is None


def test_anchors_are_eligible_documents_of_s1_days_at_the_watermark(conn: Conn) -> None:
    first = (datetime.now(UTC) - timedelta(days=5)).date()
    inside = datetime.combine(first, datetime.min.time(), UTC) + timedelta(days=2, hours=3)
    local = outlet(conn, "river.example")
    state = db_rows.outlet(conn, "capitol.example", "state")
    wire = db_rows.outlet(conn, "wire.example", "wire")
    before = inside - timedelta(days=4)  # published before S1's first day
    store(conn, local, [Doc("Bridge repairs", inside, FILLER, url_key="river.example/news/bridge"),
                        Doc("Bridge closure", inside, None, url_key="river.example/news/teaser"),
                        Doc("Bridge budget", inside, FILLER, ai_input="deny", url_key="river.example/news/deny"),
                        Doc("Old bridge", before, FILLER, url_key="river.example/old/x")])  # fmt: skip
    store(conn, state, [Doc("Capitol vote", inside, FILLER, url_key="capitol.example/politics/vote")])
    store(conn, wire, [Doc("Wire copy", inside, FILLER, url_key="wire.example/news/wire")])
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    watermark = int(row[0])
    store(conn, local, [Doc("Later story", inside, FILLER, url_key="river.example/news/later")])  # past the watermark

    anchors, ids = searcheval.anchor_candidates(conn, first, watermark)
    assert sorted(anchors, key=str) == sorted([
        Anchor("capitol.example/politics/vote", "capitol.example", "state", 3, "topic:politics"),
        Anchor("river.example/news/bridge", "river.example", "national", 3, "topic:news"),
    ], key=str)  # fmt: skip
    assert set(ids) == {a.url_key for a in anchors}


def _drafts() -> list[Draft]:
    drafts = []
    for n, (split, day, outlet_name, scope) in enumerate([("dev", 2, "river.example", "local"),
                                                           ("test", 16, "capitol.example", "state"),
                                                           ("reserve", 20, "hill.example", "national")]):  # fmt: skip
        anchor = Anchor(f"{outlet_name}/news/{n}", outlet_name, scope, day, f"topic:t{n}")
        output = {"query": f"bridge repairs {n}", "narrative": "Relevant: the repairs.", "as_of": "not a date",
                  "style": "keyword", "tags": ["local", "time-sensitive"]}  # fmt: skip
        drafts.append(Draft(draft_id("GS-T", anchor), "GS-T", anchor, split, output, "judge:gpt-6-luna@draft-gs-t-1"))
    return drafts


def test_drafts_are_a_valid_draft_golden_file_and_read_back(tmp_path: Path) -> None:
    first = date(2026, 11, 10)
    drafts = _drafts()
    items = searcheval.draft_items(drafts, first, "2026-12-08T12:00:00Z")
    assert [item["item_id"] for item in items] == sorted(d.draft_id for d in drafts)
    items_by_id = {item["item_id"]: item for item in items}
    anchor_date = first + timedelta(days=drafts[0].anchor.day - 1)
    assert items_by_id[drafts[0].draft_id]["as_of"] == anchor_date.isoformat()  # not a date: the anchor's
    assert items_by_id[drafts[0].draft_id]["tags"] == ["local", "style:keyword", "time-sensitive", "topic:t0"]
    header = searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=True)
    path = tmp_path / "gs-t.jsonl"
    searcheval.write_golden(path, header, items)
    assert golden.validate_file(path) == []
    back = searcheval.drafts_from_items(golden.read_golden_file(path).items, first)
    reviews = {d.draft_id: {"verdict": "accept"} for d in drafts}
    stamp = "2026-12-09T00:00:00Z"
    fixed = [replace(d, output={**d.output, "as_of": items_by_id[d.draft_id]["as_of"]}) for d in drafts]
    ordered = [
        sorted(kept_items(ds, reviews, first, stamp), key=lambda item: str(item["item_id"])) for ds in (back, fixed)
    ]
    assert ordered[0] == ordered[1]
    unlabelled = searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=False)
    searcheval.write_golden(path, unlabelled, items)
    assert any(p.rule == "banner" for p in golden.validate_file(path))  # model labels carry the banner


def test_two_runs_of_a_query_give_identical_ranked_ids(db: Any, conn: Conn) -> None:
    when = conn.execute("SELECT now() - interval '2 days'").fetchone()
    assert when is not None
    source = outlet(conn, "river.example")
    store(conn, source, [Doc(f"Bridge repairs {n}", when[0], f"bridge {FILLER} {n}") for n in range(5)])
    services = search_services(db.dsn)

    seen: list[bool] = []

    def factory(_connections: Any, settings: Any, _cache: Any) -> Any:
        seen.append(settings.rerank.rerank_enabled)
        return services.pipeline

    result = searcheval.determinism(as_api(db.dsn), ["bridge repairs"], factory, mode="lexical", rerank=False)
    assert result.holds and result.queries == 1 and result.served == {"lexical": 2} and len(result.watermarks) == 1
    assert seen == [False, False]  # a pipeline for each run, with the rerank switch asked for
    searcheval.determinism(as_api(db.dsn), ["bridge repairs"], factory, mode="lexical", rerank=True)
    assert seen[2:] == [True, True]

    class Shifting:  # a pipeline whose second run ranks otherwise
        def __init__(self, n: int) -> None:
            self.n = n

        async def search(self, request: Any) -> Any:
            result = await services.pipeline.search(request)
            return replace(result, items=result.items[::-1] if self.n else result.items)

    made: list[int] = []

    def shifting(_connections: Any, _settings: Any, _cache: Any) -> Any:
        made.append(len(made))
        return Shifting(made[-1])

    differs = searcheval.determinism(as_api(db.dsn), ["bridge repairs"], shifting, mode="lexical", rerank=False)
    assert differs.identical == 0 and not differs.holds
    caches: list[Any] = []

    def caching(_connections: Any, _settings: Any, cache: Any) -> Any:
        caches.append(cache)
        return services.pipeline

    shared = searcheval.determinism(
        as_api(db.dsn), ["bridge repairs"], caching, mode="lexical", rerank=False, share_embedding=True
    )
    assert shared.shared_embedding and caches[0] is not None and caches[0] is caches[1]  # one vector for both runs
    alone = searcheval.determinism(as_api(db.dsn), ["bridge repairs"], caching, mode="lexical", rerank=False)
    assert not alone.shared_embedding and caches[2:] == [None, None]  # each run embeds

    class Calling:  # a pipeline whose searches each made one Voyage call (a query embedding)
        async def search(self, request: Any) -> Any:
            result = await services.pipeline.search(request)
            call = VoyageCall(new_call_id(SYSTEM_CLOCK), Stage.QUERY_EMBEDDING, MODEL, 7, datetime.now(UTC))
            return replace(result, calls=(call,))

    metered = searcheval.determinism(as_api(db.dsn), ["bridge repairs"], lambda *_a: Calling(), mode="lexical",
                                     rerank=False)  # fmt: skip
    assert metered.voyage_calls == {"embed_query": 2} and metered.voyage_tokens == 14
    rows = conn.execute("SELECT feature::text, count(*), sum(input_tokens) FROM spend_calls GROUP BY 1").fetchall()
    assert rows == [("embed_query", 2, 14)]  # every call the runs made is a spend_calls row (M1.9a)
    fallback = searcheval.Determinism("hybrid", False, 1, 1, {"lexical": 2}, {}, 0, (5,))
    assert not fallback.holds  # served in another mode: no evidence for this one
    assert not searcheval.Determinism("lexical", False, 1, 1, {"lexical": 2}, {}, 0, (5, 6)).holds


def test_the_determinism_verdict_reads_the_required_steps_at_the_watermark() -> None:
    plan = searcheval.DETERMINISM_PLAN
    assert [(s.mode, s.rerank, s.shared) for s in plan if s.required] == [("lexical", False, False),
                                                                        ("hybrid", False, True)]  # fmt: skip

    def run(step: searcheval.DeterminismStep, identical: int = 2, watermark: int = 9) -> searcheval.Determinism:
        return searcheval.Determinism(step.mode, step.rerank, 2, identical, {step.mode: 4}, {}, 0, (watermark,),
                                      step.shared)  # fmt: skip

    held = [run(s, identical=2 if s.required else 1) for s in plan]  # the reported steps vary: no matter
    assert searcheval.determinism_passes(held, plan, 9)
    assert not searcheval.determinism_passes(held, plan, 8)  # another watermark than the snapshot's
    for i, step in enumerate(plan):
        if step.required:
            broken = [*held[:i], run(step, identical=1), *held[i + 1 :]]
            assert not searcheval.determinism_passes(broken, plan, 9)


class _View:
    def __init__(self, headline: str, description: str, body: str) -> None:
        self.headline, self.description, self.body = headline, description, body


def test_a_draft_that_copies_its_anchor_is_caught() -> None:
    view = _View("County opens the new river bridge", "A short description of the opening.", FILLER)
    assert searcheval.copies_anchor({"query": "county opens the new river bridge", "narrative": "n"}, view)
    assert searcheval.copies_anchor(
        {"query": "bridge", "narrative": "spoke with residents for about an hour about the bridge"}, view
    )  # eight words of the body in a row
    assert not searcheval.copies_anchor({"query": "river bridge opening", "narrative": "Relevant: the opening."}, view)
    assert not searcheval.copies_anchor(  # a run that only spans the headline and the description is no copy
        {"query": "x", "narrative": "the new river bridge a short description of"}, view
    )


def test_drafting_persists_every_call_drops_copies_and_resumes(conn: Conn, tmp_path: Path) -> None:
    first = (datetime.now(UTC) - timedelta(days=5)).date()
    inside = datetime.combine(first, datetime.min.time(), UTC) + timedelta(days=1)
    source = outlet(conn, "river.example")
    names = ["a", "b", "c"]
    ids = dict(zip(names, store(conn, source, [
        Doc(f"Story {n} about the county budget vote", inside, f"{n} {FILLER}", url_key=f"river.example/news/{n}")
        for n in names
    ]), strict=True))  # fmt: skip
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    views = read_documents(conn, list(ids.values()), int(row[0]), Purpose.DRAFTING)
    by_key = {f"river.example/news/{n}": views[ids[n]] for n in names}
    planned = [(Anchor(f"river.example/news/{n}", "river.example", "national", 2, "topic:news"), "dev", "keyword")
               for n in names]  # fmt: skip

    def answer(body: Any) -> dict[str, Any]:
        query = "story b about the county budget vote" if "[document" in body["input"] and " b The" in body["input"] \
            else "county budget vote"  # fmt: skip
        return {"query": query, "narrative": "Relevant: the vote.", "as_of": first.isoformat(), "style": "keyword",
                "tags": ["local"]}  # fmt: skip

    record = write_passing_record(tmp_path)
    fake = FakeOpenAI(returned="gpt-6-luna", answer=answer)
    opened: list[int] = []

    def open_style(style: str, n: int) -> Any:
        opened.append(n)
        return open_session(
            run_id=f"t-{style}", role="drafting", prompt=Prompt("draft-gs-t-keyword-1", "Draft."),
            schema_name="d", schema=DRAFT_SCHEMAS["GS-T"],
            plan=PlannedCall("1", "openai", "gpt-6-luna", 8_000, 4_000, count=n), connect=lambda: fake,
            record=vendors.load_record(record), ledger=SpendLedger(tmp_path / "ledger.jsonl"),
            prices=spend.read_prices(record),
        )  # fmt: skip

    header = searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=False)
    out, report = tmp_path / "gs-t.jsonl", tmp_path / "report.json"
    kwargs: dict[str, Any] = {"out": out, "report": report, "header": header, "first_day": first,
                              "now": lambda: "2026-12-08T12:00:00Z", "words": DEEP_DETAIL_WORDS}  # fmt: skip
    run = searcheval.draft_gs_t(planned, by_key, open_style, **kwargs)
    assert sorted(run.drafts) == sorted(draft_id("GS-T", a) for a, _s, _t in planned if a.url_key[-1] != "b")
    assert run.copied == [draft_id("GS-T", planned[1][0])]  # the headline copy is dropped, never written
    assert "story b about" not in out.read_text(encoding="utf-8").lower()
    assert opened == [3] and len(json.loads(report.read_text(encoding="utf-8"))["sessions"]) == 1
    assert json.loads(report.read_text(encoding="utf-8"))["banner"] == golden.BANNER  # AC-11: every report
    calls = len(fake.requests)
    again = searcheval.draft_gs_t(planned, by_key, open_style, **{**kwargs, "now": lambda: "2026-12-09T00:00:00Z"})
    assert len(fake.requests) == calls and opened == [3]  # nothing left to draft: no session, no call
    assert {item["labelled_at"] for item in golden.read_golden_file(out).items} == {"2026-12-08T12:00:00Z"}
    assert sorted(again.drafts) == sorted(run.drafts)

    out.unlink()
    report.unlink()
    failing = FakeOpenAI(returned="gpt-6-luna", answer=answer)
    failing_calls: list[int] = []
    written: list[int] = []

    def create(body: Any) -> Any:  # the second call fails at the vendor's end
        failing_calls.append(1)
        if len(failing_calls) == 2:  # the first draft is on disk before the next call, not only after a failure
            written.append(len(golden.read_golden_file(out).items))
            raise RuntimeError("connection reset")
        return FakeOpenAI.create_response(failing, body)

    failing.create_response = create  # type: ignore[method-assign]
    fake = failing
    with pytest.raises(RuntimeError, match="connection reset"):
        searcheval.draft_gs_t(planned, by_key, open_style, **kwargs)
    assert written == [1] and len(golden.read_golden_file(out).items) == 1  # the paid draft was never at risk
    assert len(json.loads(report.read_text(encoding="utf-8"))["sessions"]) == 1
    with pytest.raises(ValueError, match="another snapshot"):
        searcheval.draft_gs_t(
            planned, by_key, open_style, **{**kwargs, "header": {**header, "manifest_sha256": "1" * 64}}
        )


# ---- M1.9a: the re-pin after S1's repair, and the draw watermark (ADR-031) ---------------------------------------


def _manifest(tmp_path: Path, name: str, url_keys: list[str], watermark: int) -> Path:
    from es_eval import s1

    out = tmp_path / name
    header = {"kind": "header", "schema": s1.MANIFEST_SCHEMA, "documents": len(url_keys),
              "read_model_watermark": watermark}  # fmt: skip
    s1.write_manifest_rows(out, header, [{"url_key": k} for k in sorted(url_keys)])
    return out


def test_drafts_are_re_pinned_byte_for_byte_and_a_rerun_draws_at_the_recorded_watermark(
    conn: Conn, tmp_path: Path
) -> None:
    first = (datetime.now(UTC) - timedelta(days=5)).date()
    inside = datetime.combine(first, datetime.min.time(), UTC) + timedelta(days=1)
    source = outlet(conn, "river.example")
    names = ["a", "b", "c"]
    keys = [f"river.example/news/{n}" for n in names]
    ids = store(conn, source, [Doc(f"Story {n} about the county budget vote", inside, f"{n} {FILLER}", url_key=k)
                               for n, k in zip(names, keys, strict=True)])  # fmt: skip
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    watermark = int(row[0])
    views = read_documents(conn, ids, watermark, Purpose.DRAFTING)
    by_key = {k: views[i] for k, i in zip(keys, ids, strict=True)}
    planned = [(Anchor(k, "river.example", "national", 2, "topic:news"), "dev", "keyword") for k in keys]
    record = write_passing_record(tmp_path)
    fake = FakeOpenAI(returned="gpt-6-luna", answer=lambda _b: {
        "query": "county budget vote", "narrative": "Relevant: the vote.", "as_of": first.isoformat(),
        "style": "keyword", "tags": ["local"]})  # fmt: skip

    def open_style(style: str, n: int) -> Any:
        return open_session(
            run_id=f"t-{style}", role="drafting", prompt=Prompt("draft-gs-t-keyword-1", "Draft."), schema_name="d",
            schema=DRAFT_SCHEMAS["GS-T"], plan=PlannedCall("1", "openai", "gpt-6-luna", 8_000, 4_000, count=n),
            connect=lambda: fake, record=vendors.load_record(record), ledger=SpendLedger(tmp_path / "ledger.jsonl"),
            prices=spend.read_prices(record),
        )  # fmt: skip

    old = _manifest(tmp_path, "old.jsonl", keys, watermark)
    out, report = tmp_path / "gs-t.jsonl", tmp_path / "report.json"
    planned_ids = [draft_id("GS-T", a) for a, _s, _t in planned]
    extra = {"watermark": watermark, "manifest_sha256": searcheval.manifest_digest(old),
             **searcheval.draw_record(report, out, planned_ids)}  # fmt: skip
    header = searcheval.golden_header("GS-T", "draft", searcheval.manifest_digest(old), first, labelled=False)
    kwargs: dict[str, Any] = {"out": out, "report": report, "first_day": first, "words": DEEP_DETAIL_WORDS,
                              "now": lambda: "2026-12-08T12:00:00Z"}  # fmt: skip
    searcheval.draft_gs_t(planned, by_key, open_style, header=header, extra=extra, **kwargs)
    calls, drafted_lines = len(fake.requests), out.read_text(encoding="utf-8").splitlines()
    problems_before = [(p.rule, p.message) for p in golden.validate_file(out)]  # a 3-item file: its reserve share
    record_before = {k: json.loads(report.read_text(encoding="utf-8"))[k] for k in ("drawn", "top_up_rounds")}
    candidates_before, _ = searcheval.anchor_candidates(conn, first, watermark)

    # The repair: a document embedded later gets a higher ingest_seq; the manifest is rewritten with it.
    late = store(conn, source, [Doc("Story d about the county budget vote", inside, f"d {FILLER}",
                                    url_key="river.example/news/d")])  # fmt: skip
    new = _manifest(tmp_path, "new.jsonl", [*keys, "river.example/news/d"], watermark + len(late))
    done = searcheval.repin_drafts(conn, out, report, new, [*keys, "river.example/news/d"])
    assert done["changed"] and done["previous_manifest_sha256"] == [searcheval.manifest_digest(old)]
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[1:] == drafted_lines[1:]  # every item line byte-identical
    assert json.loads(lines[0]) == {**json.loads(drafted_lines[0]), "manifest_sha256": searcheval.manifest_digest(new)}
    assert [(p.rule, p.message) for p in golden.validate_file(out)] == problems_before  # the re-pin adds none
    body = json.loads(report.read_text(encoding="utf-8"))
    assert body["watermark"] == watermark and body["manifest_sha256"] == searcheval.manifest_digest(new)
    again = searcheval.repin_drafts(conn, out, report, new, [*keys, "river.example/news/d"])
    assert not again["changed"]  # idempotent

    # A rerun draws at the recorded watermark: the same candidates, no session, no call, files unchanged.
    assert searcheval.draw_watermark(report, watermark + len(late)) == watermark
    assert searcheval.draw_watermark(tmp_path / "none.json", 7) == 7
    assert searcheval.anchor_candidates(conn, first, watermark)[0] == candidates_before
    before = (out.read_bytes(), report.read_bytes())
    header_new = {**header, "manifest_sha256": searcheval.manifest_digest(new)}
    searcheval.draft_gs_t(planned, by_key, open_style, header=header_new, extra=extra, **kwargs)
    assert len(fake.requests) == calls and (out.read_bytes(), report.read_bytes()) == before
    assert searcheval.draw_record(report, out, planned_ids) == record_before
    with pytest.raises(ValueError, match="another snapshot"):  # still refused on another snapshot
        searcheval.draft_gs_t(planned, by_key, open_style, header=header, extra=extra, **kwargs)


def test_a_re_pin_is_refused_for_an_anchor_not_listed_not_listable_or_past_the_draw(conn: Conn, tmp_path: Path) -> None:
    first = (datetime.now(UTC) - timedelta(days=5)).date()
    inside = datetime.combine(first, datetime.min.time(), UTC) + timedelta(days=1)
    source = outlet(conn, "river.example")
    key = "river.example/news/a"
    store(conn, source, [Doc("Story a", inside, FILLER, url_key=key)])
    seq = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert seq is not None
    item = {"item_id": "gs-t-d0", "set": "GS-T", "text": "q", "narrative": "n", "as_of": first.isoformat(),
            "anchors": [key], "anchor_outlet": "river.example", "anchor_scope": "national",
            "anchor_date": first.isoformat(), "tags": ["topic:news", "style:keyword"], "split": "dev",
            "labeler": "judge:gpt-6-luna@draft-gs-t-keyword-1", "provisional": True, "labels": {},
            "labelled_at": "2026-12-08T12:00:00Z"}  # fmt: skip
    drafts, report = tmp_path / "gs-t.jsonl", tmp_path / "report.json"
    searcheval.write_golden(drafts, searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=False), [item])
    manifest = _manifest(tmp_path, "m.jsonl", [key], int(seq[0]))
    kept = drafts.read_bytes()
    for listed, watermark, message in (([], int(seq[0]), "not in the rewritten manifest"),
                                       ([key], int(seq[0]) - 1, "past the draw's watermark")):  # fmt: skip
        report.write_text(json.dumps({"watermark": watermark, "manifest_sha256": "0" * 64}), encoding="utf-8")
        with pytest.raises(searcheval.RepinError, match=message):
            searcheval.repin_drafts(conn, drafts, report, manifest, listed)
    assert drafts.read_bytes() == kept  # nothing rewritten on a refusal
    gone = "river.example/news/gone"  # listed in the manifest, but no listable document holds it
    searcheval.write_golden(drafts, searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=False),
                            [{**item, "anchors": [gone]}])  # fmt: skip
    report.write_text(json.dumps({"watermark": int(seq[0]), "manifest_sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(searcheval.RepinError, match="not listable"):
        searcheval.repin_drafts(conn, drafts, report, manifest, [gone])


# ---- M1.9 pass 2: the deep-detail top-up (ADR-034) ----------------------------------------------------------------


def test_the_deep_top_up_drafts_long_anchors_drops_untagged_drafts_and_replays_its_plan(
    conn: Conn, tmp_path: Path
) -> None:
    first = (datetime.now(UTC) - timedelta(days=5)).date()
    inside = datetime.combine(first, datetime.min.time(), UTC) + timedelta(days=1)
    source = outlet(conn, "river.example")
    long_body = " ".join([FILLER] * 40)  # about 800 words
    names = ["a", "b", "c", "short"]
    bodies = [long_body, long_body, long_body, FILLER]
    ids = dict(zip(names, store(conn, source, [
        Doc(f"Story {n} about the county budget vote", inside, body, url_key=f"river.example/news/{n}")
        for n, body in zip(names, bodies, strict=True)
    ]), strict=True))  # fmt: skip
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    watermark = int(row[0])
    assert searcheval.long_anchors(conn, watermark, 700) == {f"river.example/news/{n}" for n in "abc"}
    seq_c = conn.execute("SELECT ingest_seq FROM documents WHERE url_key = 'river.example/news/c'").fetchone()
    assert seq_c is not None
    assert searcheval.long_anchors(conn, int(seq_c[0]) - 1, 700) == {f"river.example/news/{n}" for n in "ab"}

    anchors = {n: Anchor(f"river.example/news/{n}", "river.example", "national", 2, "topic:news") for n in names}
    report = tmp_path / "deep.json"
    planned = [(anchors[n], "dev", "keyword") for n in "abc"]
    report.write_text(json.dumps({"planned": [[a.url_key, s, t] for a, s, t in planned]}), encoding="utf-8")
    assert searcheval.plan_deep_top_up(list(anchors.values()), [], [], {"dev": 9}, seed=1, report=report) == planned
    with pytest.raises(ValueError, match="no candidates now"):
        searcheval.plan_deep_top_up([anchors["a"]], [], [], {"dev": 9}, seed=1, report=report)

    views = read_documents(conn, list(ids.values()), watermark, Purpose.DRAFTING)
    by_key = {f"river.example/news/{n}": views[ids[n]] for n in names}

    def answer(body: Any) -> dict[str, Any]:
        tags = ["local"] if "Story b" in body["input"] else ["deep-detail", "local"]  # b's draft forgets the tag
        return {"query": "county budget vote", "narrative": "Relevant: the vote.", "as_of": first.isoformat(),
                "style": "keyword", "tags": tags}  # fmt: skip

    record = write_passing_record(tmp_path)
    fake = FakeOpenAI(returned="gpt-6-luna", answer=answer)

    def open_style(style: str, n: int) -> Any:
        return open_session(
            run_id=f"t-{style}", role="drafting", prompt=Prompt("draft-gs-t-keyword-deep-1", "Draft deep."),
            schema_name="d", schema=DRAFT_SCHEMAS["GS-T"],
            plan=PlannedCall("1", "openai", "gpt-6-luna", 8_000, 4_000, count=n), connect=lambda: fake,
            record=vendors.load_record(record), ledger=SpendLedger(tmp_path / "ledger.jsonl"),
            prices=spend.read_prices(record),
        )  # fmt: skip

    header = searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=False)
    out = tmp_path / "gs-t.jsonl"
    kwargs: dict[str, Any] = {"out": out, "report": report, "header": header, "first_day": first,
                              "now": lambda: "2026-12-09T12:00:00Z", "words": DEEP_DETAIL_WORDS,
                              "extra": {"planned": [[a.url_key, s, t] for a, s, t in planned]},
                              "require_tag": searcheval.DEEP_TAG}  # fmt: skip
    run = searcheval.draft_gs_t(planned, by_key, open_style, **kwargs)
    assert sorted(run.drafts) == sorted(draft_id("GS-T", anchors[n]) for n in "ac")
    assert run.untagged == [draft_id("GS-T", anchors["b"])]  # paid, dropped, never written
    assert json.loads(report.read_text(encoding="utf-8"))["untagged"] == run.untagged
    assert all("deep-detail" in item["tags"] for item in golden.read_golden_file(out).items)
    calls = len(fake.requests)
    searcheval.draft_gs_t(planned, by_key, open_style, **kwargs)
    assert len(fake.requests) == calls  # a rerun drafts nothing: kept and untagged anchors are done


# ---- M1.9 pass 2: GS-K by construction (§10.7; Q-105) -------------------------------------------------------------


def test_gs_k_known_items_are_the_anchor_and_its_group_at_the_watermark(conn: Conn) -> None:
    from tests.db.test_search_pipeline import group

    first = (datetime.now(UTC) - timedelta(days=5)).date()
    inside = datetime.combine(first, datetime.min.time(), UTC) + timedelta(days=1)
    source = outlet(conn, "river.example")
    a, b, c, solo = store(conn, source, [Doc(f"Story {n}", inside, FILLER, url_key=f"river.example/news/{n}")
                                         for n in ("a", "b", "c", "solo")])  # fmt: skip
    group(conn, [a, b, c], a)
    seq = conn.execute("SELECT ingest_seq FROM documents WHERE document_id = %s", [c]).fetchone()
    assert seq is not None
    keys = ["river.example/news/a", "river.example/news/solo"]
    at_all = searcheval.syndication_groups(conn, keys, 10**9)
    assert at_all == {"river.example/news/a": [f"river.example/news/{n}" for n in "abc"],
                      "river.example/news/solo": ["river.example/news/solo"]}  # fmt: skip
    before_c = searcheval.syndication_groups(conn, keys, int(seq[0]) - 1)  # a later member is not yet known
    assert "river.example/news/c" not in before_c["river.example/news/a"]
    assert solo


def test_a_drawn_gs_k_set_validates_under_the_construction_labeler_half_each_mode() -> None:
    from es_eval.drafting import draw_anchors

    from tests.unit.test_eval_drafting import _candidates

    drawn = draw_anchors(_candidates(per_day=8), "GS-K", seed=5)
    groups = {a.url_key: [a.url_key] for a, _s in drawn}
    first = date(2026, 11, 10)
    items = searcheval.gs_k_items(drawn, groups, first, seed=5, labelled_at="2026-12-09T15:00:00Z")
    header = searcheval.golden_header("GS-K", "frozen", "0" * 64, first, labelled=False)
    assert golden.validate_golden_file(golden.GoldenFile(header, items)) == []
    modes = [item["labels"]["mode"] for item in items]
    assert len(items) == 400 and modes.count("headline") == modes.count("rare-keywords") == 200
    assert all(item["labeler"] == golden.GS_K_LABELER and not item["provisional"] for item in items)
    assert all("text" not in item and "narrative" not in item for item in items)  # no headline is committed
    assert searcheval.gs_k_items(drawn, groups, first, seed=5, labelled_at="2026-12-09T15:00:00Z") == items


def test_gs_m_seeds_are_thirty_stratified_text_free_records_without_labels() -> None:
    from es_eval.drafting import draw_anchors

    from tests.unit.test_eval_drafting import _candidates

    first = date(2026, 11, 10)
    drawn = draw_anchors(_candidates(), "GS-M", seed=5)
    seeds = searcheval.gs_m_seeds(drawn, first)
    assert len(seeds) == 30 and len({s["url_key"] for s in seeds}) == 30
    assert Counter(s["split"] for s in seeds) == {"dev": 18, "test": 6, "reserve": 6}  # 60/20/20 of 30, for reporting
    assert sum(s["scope"] == "local" for s in seeds) >= 9  # local at least 30% (§10.7 "Anchors")
    assert all(set(s) == {"url_key", "outlet", "scope", "date", "topic", "split"} for s in seeds)  # no text, no label
    by_key = {a.url_key: a for a, _s in drawn}
    assert all(s["date"] == (first + timedelta(days=by_key[s["url_key"]].day - 1)).isoformat() for s in seeds)
    assert [s["url_key"] for s in seeds] == sorted(by_key)
    assert searcheval.gs_m_seeds(draw_anchors(_candidates(), "GS-M", seed=5), first) == seeds
