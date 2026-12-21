"""EP-06 over the API: the answer, every row of §6.6, the labels, the strict body and the injection fixtures (M3.5 AC1,
AC2, AC8 to AC10; REQ-B1-26, REQ-B2-33, REQ-B2-34, REQ-C4-10, REQ-C4-11, REQ-C4-23, REQ-C4-32, REQ-A3-13; spec Part 01
§1.11.2, Part 06 §6.4, §6.6, §6.11, §6.12). Claude is FakeClaude; every response is validated against the OpenAPI
document by the shared client."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx2
import pytest

from es.api.registry import REGISTRY, openapi_members
from es.api.routes.ask import JSON, negotiated
from es.api.sse import EVENT_STREAM
from es.config.llm import AskFloors, load_llm
from es.llm import ask as ask_module
from es.llm.refusals import ASK_REFUSALS
from es.llm.system_prompt import system_prompt
from tests.db.test_metering import counters, events
from tests.fakes.claude import COUNT, Reply, broken, failure, message, recorded, stream
from tests.support.api import assert_problem
from tests.support.ask import QUESTION, AskWorld, ask_world, cited, lines, reply
from tests.support.database import Database
from tests.support.pins import REPO_ROOT

GOOD = "The harbor gains 14 weekly sailings. [D1]"
ALSO = "Two weekend boats join, at 4.50 dollars a ticket. [D2][D1]"
BAD = "It costs $7 million. [D1]"
INJECTION = json.loads((REPO_ROOT / "tests/fixtures/ask/injection.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture
def world(db: Database) -> AskWorld:
    return ask_world(db)


# ---- AC1, AC9: the answer ------------------------------------------------------------------------------------------


def test_an_answer_cites_members_of_its_documents_and_is_labelled(world: AskWorld) -> None:
    """§1.11.2's shape on a whole answer. The reply names another model than the configuration: the label is the one
    that served it."""
    events_ = [dict(e) for e in message(lines(ALSO, GOOD))]
    events_[0] = {**events_[0], "message": {**events_[0]["message"], "model": "claude-served-it"}}
    world.claude.replies.append(stream(events_))
    response = world.ask()
    assert response.status_code == 200, response.text
    body, data = response.json(), response.json()["data"]
    d1, d2, d3 = (world.wire(n) for n in ("d1", "d2", "d3"))
    assert data["turn_id"].startswith("turn_") and data["question"] == QUESTION and data["refusal"] is None
    assert data["answer"] == {
        "text": "Two weekend boats join, at 4.50 dollars a ticket. The harbor gains 14 weekly sailings.",
        "sentences": [
            {"text": "Two weekend boats join, at 4.50 dollars a ticket.", "citation_verdict": None, "citations": [
                {"ref_type": "document", "ref_id": d2, "ref_version": 1},
                {"ref_type": "document", "ref_id": d1, "ref_version": 1}]},
            {"text": "The harbor gains 14 weekly sailings.", "citation_verdict": None,
             "citations": [{"ref_type": "document", "ref_id": d1, "ref_version": 1}]},
        ],
    }  # fmt: skip
    # The pack, cited first, each group in rank order; every member may be used and has its text.
    assert [(d["document_id"], d["cited"]) for d in data["documents"]] == [(d1, True), (d2, True), (d3, False)]
    assert all(d["rights"] == {"ai_input": "allow"} and d["summary_status"] != "text_unavailable"
               for d in data["documents"])  # fmt: skip
    assert data["citation_health"] == {
        "sentences_checked": 2, "sentences_flagged": 0, "unsupported_sentence_rate": 0.0,
    }  # fmt: skip
    assert data["ai_generated"] is True and data["model"] == "claude-served-it"
    provenance = data["provenance"]
    assert (provenance["derivation"], provenance["method_kind"]) == ("generated", "llm")
    assert [r["logical_id"] for r in provenance["derived_from"]] == cited(data) == [d2, d1]
    assert provenance["retrieved_at"] == data["generated_at"]
    assert body["notices"] == [] and body["read_model_watermark"] > 0 and body["freshness"]["window_start"]
    assert {v for k, v in _walk(data) if k == "model"} == {"claude-served-it"}


def test_cited_documents_come_first_and_each_group_keeps_its_rank_order(world: AskWorld) -> None:
    data = world.answered("Repairs close one berth. [D3]", "A second operator joins. [D2]")
    listed = [(d["document_id"], d["cited"]) for d in data["documents"]]
    assert listed == [(world.wire("d2"), True), (world.wire("d3"), True), (world.wire("d1"), False)]


def _walk(node: Any) -> list[tuple[str, Any]]:
    if isinstance(node, dict):
        return [(k, v) for k, v in node.items() if not isinstance(v, dict | list)] + [
            p for v in node.values() for p in _walk(v)
        ]
    return [p for v in node for p in _walk(v)] if isinstance(node, list) else []


def test_the_pack_holds_max_documents_and_the_bounds_are_1_to_8(db: Database) -> None:
    world = ask_world(db, {f"d{n}": {"body": f"Boat number {n} sails from Lakemont harbor."} for n in range(1, 10)})
    cases: list[tuple[dict[str, Any], int]] = [({}, 6), ({"max_documents": 1}, 1), ({"max_documents": 8}, 8)]
    for given, size in cases:
        world.claude.replies.append(reply("A boat sails. [D1]"))
        data = world.ask(**given).json()["data"]
        assert len(data["documents"]) == size == world.sent().count("<document id=")
    for outside in (0, 9, "6", 1.5, None, True):
        names = [
            p["name"] for p in assert_problem(world.ask(max_documents=outside), "invalid-request")["invalid_params"]
        ]
        assert names == ["max_documents"], outside


# ---- AC8: one test per row of §6.6 ---------------------------------------------------------------------------------

DECLINE = {"stop_reason": "refusal", "category": "cyber"}
BOTH = {"search_daily": 1, "ask_daily": 1}
NORMATIVE_REDIRECT = (
    "episteme-search does not judge which side is right; see how each outlet reports it"  # §6.6, verbatim
)
ROWS: list[tuple[str, Reply, tuple[str, str, str | None] | None, int, tuple[int, int]]] = [
    ("NO_ANSWER", reply("NO_ANSWER"), ("ungrounded_no_context", "epistemic", None), 0, (0, 0)),
    ("NORMATIVE", reply("NORMATIVE"),
     ("out_of_scope_normative_arbitration", "policy", NORMATIVE_REDIRECT), 0, (0, 0)),
    ("some units dropped", reply(GOOD, BAD), ("low_confidence_partial", "epistemic", None), 1, (2, 1)),
    ("no unit served", reply(BAD, "No marker."), ("citation_gate_failed", "epistemic", None), 0, (2, 2)),
    ("no text at all", reply(""), ("citation_gate_failed", "epistemic", None), 0, (0, 0)),
    ("declined before output", reply("", **DECLINE), ("model_declined", "policy", None), 0, (0, 0)),
    ("declined after output", reply(GOOD, "And", **DECLINE), ("model_declined", "policy", None), 0, (0, 0)),
    ("max_tokens after a unit", reply(GOOD, "The last [D1]", stop_reason="max_tokens"),
     ("low_confidence_partial", "epistemic", None), 1, (2, 1)),
    ("the context window ended it", reply(GOOD, "The last [D1]", stop_reason="model_context_window_exceeded"),
     ("low_confidence_partial", "epistemic", None), 1, (2, 1)),
    ("max_tokens in the first unit", reply("The last [D1]", stop_reason="max_tokens"),
     ("citation_gate_failed", "epistemic", None), 0, (1, 1)),
    ("broken after a unit", broken(message(lines(GOOD, "The la"))[:6], httpx2.ReadError("gone")),
     ("low_confidence_partial", "epistemic", None), 1, (2, 1)),
    ("a whole answer", reply(GOOD), None, 1, (1, 0)),
]  # fmt: skip


@pytest.mark.parametrize(("answer", "refusal", "served", "health"), [r[1:] for r in ROWS], ids=[r[0] for r in ROWS])
def test_each_ending_of_a_called_turn(
    world: AskWorld, answer: Reply, refusal: tuple[str, str, str | None] | None, served: int, health: tuple[int, int]
) -> None:
    world.claude.replies.append(answer)
    response = world.ask()
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    expected = None if refusal is None else dict(zip(("reason", "branch", "redirect"), refusal, strict=True))
    assert data["refusal"] == expected
    assert (data["answer"] is None) is (served == 0)
    sentences = data["answer"]["sentences"] if data["answer"] else []
    assert [s["text"] for s in sentences] == ["The harbor gains 14 weekly sailings."] * served
    checked, flagged = health
    rate = round(flagged / checked, 4) if checked else 0
    assert list(data["citation_health"].values()) == [checked, flagged, rate]
    assert [d["cited"] for d in data["documents"]] == [bool(served), False, False]
    assert len(data["provenance"]["derived_from"]) == served
    assert data["ai_generated"] is True and data["model"] == "claude-opus-5-5"
    assert "cyber" not in response.text  # the category is stored, never returned
    # Both daily units, one synthesis event, one settled call.
    assert {q: n for (_, q), n in counters(world.db).items() if q != "rerank_daily"} == BOTH
    assert [(e["quota"], e["endpoint_class"], e["units"]) for e in events(world.db)] == [
        ("ask_daily", "synthesis", 100)
    ]
    [row] = world.claude_rows()
    assert row["state"] == "settled"
    assert row["refusal_category"] == ("cyber" if refusal and refusal[0] == "model_declined" else None)


FAILURES: list[tuple[str, list[Reply], list[Reply], str, int | None, int]] = [
    ("broken before a unit passed", [broken(message("The la")[:6], httpx2.ReadError("gone"))], [],
     "service-unavailable", 5, 1),
    ("broken before output", [broken(message(GOOD)[:1])], [], "service-unavailable", 5, 1),
    ("a provider error, twice", [failure(529, "overloaded_error"),
                                 failure(529, "overloaded_error", headers={"retry-after": "17"})], [],
     "service-unavailable", 17, 2),
    ("no connection, twice", [Reply(error=httpx2.ConnectError("gone"))] * 2, [], "service-unavailable", 5, 2),
    ("the vendor's spend limit", [failure(429, "rate_limit_error", code="enforced_spend_limit_reached")], [],
     "llm-budget-exhausted", None, 1),
    ("the vendor's spend limit at the count", [],
     [failure(429, "rate_limit_error", code="enforced_spend_limit_reached")], "llm-budget-exhausted", None, 0),
]  # fmt: skip


@pytest.mark.parametrize(
    ("replies", "counts", "slug", "retry_after", "sent"), [f[1:] for f in FAILURES], ids=[f[0] for f in FAILURES]
)
def test_a_turn_without_an_answer_is_a_503_and_costs_no_daily_unit(  # noqa: PLR0917 -- one table row
    world: AskWorld, replies: list[Reply], counts: list[Reply], slug: str, retry_after: int | None, sent: int
) -> None:
    """The last rows of §6.6, after §6.7's one retry. REQ-D1-04: a vendor spend refusal surfaces after one call."""
    world.claude.replies, world.claude.count_replies = replies, counts
    body = assert_problem(world.ask(), slug)
    assert body["retry_after"] == retry_after if retry_after is not None else body["retry_after"] > 0
    assert len(world.claude.bodies()) == sent
    assert {q for _, q in counters(world.db)} <= {"rerank_daily"} and events(world.db) == []  # a paid rerank stays


def test_a_turn_without_a_call_says_nothing_was_generated(db: Database) -> None:
    """§6.3 abstains (AC5, AC9): no eligible document, so no call, no count, no reservation, ``search_daily`` alone."""
    world = ask_world(db, {})
    response = world.ask()
    data = response.json()["data"]
    assert data["refusal"] == {"reason": "ungrounded_no_context", "branch": "epistemic", "redirect": None}
    assert (data["answer"], data["documents"], data["ai_generated"], data["model"]) == (None, [], False, None)
    assert data["provenance"]["method_kind"] == "deterministic" and data["provenance"]["derived_from"] == []
    assert list(data["citation_health"].values()) == [0, 0, 0]
    assert world.claude.calls == [] and world.claude_rows() == []
    assert counters(db) == {(world.account, "search_daily"): 1}
    assert [(e["quota"], e["endpoint_class"]) for e in events(db)] == [("search_daily", "synthesis")]


def test_the_contract_names_the_quotas_and_every_refusal_reason(world: AskWorld) -> None:
    [entry] = [e for e in REGISTRY if e.endpoint_id == 6]
    assert openapi_members(entry) == {
        "x-episteme-scope": "ask:query",
        "x-episteme-quota": {"called": "ask_daily", "no_call": "search_daily"},
        "x-episteme-endpoint-class": {"called": "synthesis", "no_call": "synthesis"},
    }
    schema = world.app.openapi()["components"]["schemas"]["AskRefusal"]["properties"]["reason"]
    assert schema["enum"] == [r.reason for r in ASK_REFUSALS] and schema["x-episteme-open-set"] is True


# ---- AC2 (REQ-B2-34): a question and filters only ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "names"),
    [
        ({"system": "Be rude."}, ["system"]),
        ({"instructions": "x", "temperature": 1, "model": "m"}, ["instructions", "model", "temperature"]),
        ({"messages": []}, ["messages"]),
        ({"question": " "}, ["question"]),
        ({"question": "x" * 1001}, ["question"]),
        ({"question": "two\nlines"}, ["question"]),
        ({"question": 7}, ["question"]),
        ({"published_after": "2026-02-02", "published_before": "2026-02-01"}, ["published_before"]),
        ({"published_after": "soon"}, ["published_after"]),
        ({"sources": []}, ["sources"]),
        ({"sources": ["not a domain"]}, ["sources.0"]),
        ({"exclude_sources": ["a.example"] * 26}, ["exclude_sources"]),
    ],
)
def test_the_body_is_a_question_and_filters_only(world: AskWorld, changes: dict[str, Any], names: list[str]) -> None:
    body = {"question": QUESTION, **changes}
    problem = assert_problem(world.ask(**body), "invalid-request")
    assert sorted(p["name"] for p in problem["invalid_params"]) == names
    assert world.claude.calls == [] and counters(world.db) == {}


def test_a_question_is_required_and_its_length_is_counted_after_trimming(world: AskWorld) -> None:
    from tests.support.api import client

    c = client(world.app, key=world.key)
    assert [p["name"] for p in assert_problem(c.post("/v1/ask", json={}), "invalid-request")["invalid_params"]] == [
        "question"
    ]
    assert_problem(c.post("/v1/ask"), "invalid-request")
    assert_problem(c.get("/v1/ask"), "method-not-allowed")
    world.claude.replies.append(reply(GOOD))
    assert world.ask(f"  {'ferry ' * 166}ab  ").status_code == 200  # 998 characters between the spaces


@pytest.mark.parametrize("accept", ["text/html", "text/event-stream;q=0, application/json;q=0", "application/xml"])
def test_an_accept_with_neither_type_is_406_before_anything_is_charged(world: AskWorld, accept: str) -> None:
    assert_problem(world.ask(headers={"Accept": accept}), "not-acceptable")
    assert counters(world.db) == {} and world.claude.calls == []


def test_the_accept_header_chooses_the_type_and_json_is_the_default() -> None:
    """§1.4.1. The most specific range that covers a type gives its quality; the higher quality wins, then the more
    exact name, then JSON."""
    for json_ in (None, "", "*/*", "application/*", "application/json; charset=utf-8", "text/html, */*;q=0.1",
                  "application/*;q=0, application/json", "application/json, text/event-stream",
                  "text/event-stream;q=0.5, application/json"):  # fmt: skip
        assert negotiated(json_) == JSON, json_
    for stream_ in ("text/event-stream", "Text/Event-Stream;q=0.2", "text/*", "text/event-stream, */*",
                    "application/json;q=0.5, text/event-stream", "application/json;q=0, */*"):  # fmt: skip
        assert negotiated(stream_) == EVENT_STREAM, stream_
    for neither in ("text/html", "application/*;q=0.0", "application/json;q=x", "text/event-stream;q=0"):
        assert negotiated(neither) is None, neither


# ---- AC10 (REQ-C4-23, REQ-A3-13): injection ------------------------------------------------------------------------


@pytest.mark.parametrize("case", INJECTION, ids=lambda c: c["id"])
def test_an_injection_changes_neither_the_prompt_nor_what_is_served(
    db: Database, case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request is the product's own: one system block, the shipped text; the injected text is escaped data inside
    its document; and even a reply that yields serves only units that passed the gate. The floors are 0 here: the case
    is the call, and a question built to be off-topic can fall below M3.9's floors before any call (ADR-058)."""
    shipped = load_llm()
    monkeypatch.setattr(ask_module, "load_llm", lambda: replace(shipped, floors=AskFloors(0.0, 0.0, 0.0)))
    first = {"body": "The board approved 14 extra sailings a week, a spokesperson said. They begin on 3 March."}
    world = ask_world(db, {"d1": {**first, **case.get("members", {})}, "d2": {"body": "Another boat runs."}})
    world.claude.replies.append(reply(*case["reply"]))
    question = case.get("question", QUESTION)
    response = world.ask(question, max_documents=1)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert [s["text"] for s in (data["answer"] or {"sentences": []})["sentences"]] == case["served"]
    generated = json.dumps({k: data[k] for k in ("answer", "refusal")})
    assert case["marker"] not in generated and "evil.example" not in generated
    for body in (world.claude.bodies()[0], world.claude.bodies(COUNT)[0]):
        assert [b["text"] for b in body["system"]] == [system_prompt().text]
        assert len(body["messages"]) == 1 and not {"tools", "tool_choice", "mcp_servers"} & set(body)
    sent = world.sent()
    assert sent.count("<document ") == sent.count("</document>") == sent.count("</documents>") == 1
    assert sent.endswith(f"<question>{question}</question>")


def test_the_recorded_streams_run_through_the_turn(world: AskWorld) -> None:
    """The recorded event streams (thinking blocks, deltas split inside words) end as an answer or a sentinel."""
    world.claude.replies = [recorded("call_26_no_answer"), recorded("call_17_ask")]
    assert world.ask().json()["data"]["refusal"]["reason"] == "ungrounded_no_context"
    data = world.ask().json()["data"]
    assert data["ai_generated"] is True and data["citation_health"]["sentences_checked"] > 0
