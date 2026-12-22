"""``es-admin legal`` intake, the ``request_ref`` check and the 3-year retention against a migrated clone (spec Part 02
§2.8, §2.9, §2.12; Part 08 §8.10, §8.12; Part 03 §3.6.1; REQ-B2-21, REQ-B2-22, REQ-C6-28, REQ-C6-27's launch check;
M4b.4).

The commands run through ``es-admin``'s ``main`` as ``es_api`` (the role §8.12's commands connect as); the checks read
as the owner. Requesters, addresses and URLs are invented (``*.example``, ``*.test``, ``@example.invalid``)."""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.console import legal as legal_pages
from es.db.suppressions import Applied, Scope, Suppression, SuppressionError, apply_suppression
from es.domain.rights import SuppressionBasis as Basis
from es.domain.rights import SuppressionEffect as Effect
from es.ingest.canon import default_canonicalizer
from es.ops import admin
from es.registry import loader
from es.shell.legal import DMCA_ELEMENTS, REPLY_TEMPLATE, reply_due_date
from es.worker.retention import LEGAL_YEARS, retention_monthly
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, run
from tests.support.registry import fixture_registry

type Conn = psycopg.Connection[Any]

GAZETTE = "gazette.example"
FRIDAY = "2026-12-18T15:00:00+00:00"  # a Friday: the one reply is due the Tuesday after
DUE = date(2026, 12, 22)
ALL = tuple(DMCA_ELEMENTS)
URL = "https://gazette.example/politics/a"


class Cli:
    """``es-admin`` as the operator runs it: exit code, standard output, standard error."""

    def __init__(self, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
        self.capfd, self.monkeypatch = capfd, monkeypatch

    def __call__(self, *argv: str) -> tuple[int, str, str]:
        self.capfd.readouterr()
        # main installs its handler on this test's standard error when the logger has none; pytest's log capture adds
        # its own to a logger that does not propagate, so each run starts from no handler.
        self.monkeypatch.setattr(admin.log, "handlers", [])
        code = admin.main(list(argv))
        out, err = self.capfd.readouterr()
        return code, out, err

    def ok(self, *argv: str) -> tuple[str, str]:
        code, out, err = self(*argv)
        assert code == 0, err
        return out, err

    def refused(self, *argv: str) -> str:
        code, _, err = self(*argv)
        assert code == 1, err
        return err

    def add(self, kind: str, *extra: str) -> tuple[str, str, str]:
        """``legal add``: the new request's id, standard output and standard error."""
        out, err = self.ok("legal", "add", "--kind", kind, *extra)
        match = re.match(r"request ([0-9a-f-]{36})  ", out)
        assert match is not None, out
        return match.group(1), out, err

    def dmca(self, elements: tuple[str, ...], *extra: str) -> tuple[str, str]:
        flags = [a for e in elements for a in ("--element", e)]
        request_id, out, _ = self.add("dmca_notice", "--url", URL, "--received", FRIDAY, *flags, *extra)
        return request_id, out

    def publisher(self, dmarc: str, *, domain: str = GAZETTE, scope: str = "host", effect: str = "ai_off") -> str:
        request_id, _, _ = self.add("publisher_request", "--domain", domain, "--scope", scope, "--effect", effect,
                                    "--dmarc", dmarc, "--email", "press@example.invalid")  # fmt: skip
        return request_id

    def state(self, request_id: str, state: str, *extra: str) -> tuple[int, str, str]:
        return self("legal", "state", request_id, state, "--reason", "operator decision", *extra)


@pytest.fixture
def cli(db: Database, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> Cli:
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
    return Cli(capfd, monkeypatch)


def _request(conn: Conn, request_id: str) -> dict[str, Any]:
    cur = conn.execute("SELECT *, kind::text AS kind, state::text AS state FROM legal_requests WHERE request_id = %s",
                       [request_id])  # fmt: skip
    names = [c.name for c in cur.description or ()]
    row = cur.fetchone()
    assert row is not None
    return dict(zip(names, row, strict=True))


def _decisions(conn: Conn, request_id: str) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT actor, action, object_kind, old_value, new_value FROM audit_log WHERE object_id = %s ORDER BY audit_id",
        [request_id],
    ).fetchall()


def _accepted(cli: Cli, request_id: str) -> None:
    code, _, err = cli.state(request_id, "accepted")
    assert code == 0, err


# ---- REQ-B2-21, REQ-C6-28: the DMCA checklist and the one reply ------------------------------------------------------


def test_a_complete_dmca_notice_is_received_with_no_reply_and_one_audit_row(cli: Cli, conn: Conn) -> None:
    request_id, out = cli.dmca(ALL)
    assert out.splitlines() == [f"request {request_id}  dmca_notice  received"]
    row = _request(conn, request_id)
    assert (row["state"], row["target_urls"], row["closed_at"]) == ("received", [URL], None)
    assert row["statements"] == {"elements": dict.fromkeys(ALL, True)}
    assert row["received_at"] == datetime.fromisoformat(FRIDAY)
    assert _decisions(conn, request_id) == [
        ("es-admin", "legal.decide", "legal_request", None,
         {"state": "received", "kind": "dmca_notice", "missing": []}),
    ]  # fmt: skip


@pytest.mark.parametrize("missing", ALL)
def test_each_missing_element_gives_needs_info_and_the_reply_only_for_i_v_or_vi(
    cli: Cli, conn: Conn, missing: str
) -> None:
    """REQ-B2-21: the due reply is printed when only (i), (v) or (vi) is missing, and not when (ii), (iii) or (iv)
    is."""
    request_id, out = cli.dmca(tuple(e for e in ALL if e != missing))
    row = _request(conn, request_id)
    assert row["state"] == "needs_info"
    assert f"missing: {missing}" in out.splitlines()
    due = missing in ("i", "v", "vi")
    assert ("the one reply is due by" in out) is due
    assert ("reply_due_on" in row["statements"]) is due
    if due:
        assert reply_due_date(row["received_at"]) == DUE
        assert f"the one reply is due by {DUE.isoformat()} " in out
        assert row["statements"]["reply_due_on"] == DUE.isoformat()
        assert f"Subject: Your notice {request_id}: elements missing" in out
        assert f"Missing:\n\n{DMCA_ELEMENTS[missing]}\n\nTo complete it" in out
        assert "We received your notice on 2026-12-18 15:00 UTC." in out
    else:
        assert "Subject:" not in out
    [(_, _, _, old, new)] = _decisions(conn, request_id)
    assert old is None and new == {"state": "needs_info", "kind": "dmca_notice", "missing": [missing]}


def test_two_missing_non_identifying_elements_list_both_lines(cli: Cli, conn: Conn) -> None:
    request_id, out = cli.dmca(("ii", "iii", "iv"))
    assert "missing: i, v, vi" in out
    lines = "\n".join(DMCA_ELEMENTS[e] for e in ("i", "v", "vi"))
    assert f"Missing:\n\n{lines}\n\nTo complete it" in out
    assert _request(conn, request_id)["statements"]["reply_due_on"] == DUE.isoformat()


def test_legal_replied_records_once_and_only_on_a_request_due_a_reply(cli: Cli, conn: Conn) -> None:
    """REQ-B2-21: ``legal replied`` is refused a second time, and on a request that is not due a reply."""
    due_id, _ = cli.dmca(("ii", "iii", "iv", "v", "vi"))
    _, err = cli.ok("legal", "replied", due_id)
    assert "the reply recorded as sent at" in err
    sent = _request(conn, due_id)["statements"]["reply_sent_at"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", sent)
    assert "the reply was recorded at" in cli.refused("legal", "replied", due_id)
    assert _request(conn, due_id)["statements"]["reply_sent_at"] == sent  # unchanged
    replied = [d for d in _decisions(conn, due_id) if d[1] == "legal.replied"]
    assert replied == [("es-admin", "legal.replied", "legal_request", None, {"reply_sent_at": sent})]

    not_due_id, _ = cli.dmca(("i", "iii", "iv", "v", "vi"))  # (ii) missing: no reply
    complete_id, _ = cli.dmca(ALL)
    publisher_id = cli.publisher("fail")
    for request_id in (not_due_id, complete_id, publisher_id):
        assert "no reply is due on this request" in cli.refused("legal", "replied", request_id)
        assert "reply_sent_at" not in _request(conn, request_id)["statements"]
    assert "no legal request" in cli.refused("legal", "replied", "01900000-0000-7000-8000-000000000000")
    assert "not a request id" in cli.refused("legal", "replied", "LR-1")


def test_a_dmca_notice_without_a_url_is_refused(cli: Cli, conn: Conn) -> None:
    assert "--url" in cli.refused("legal", "add", "--kind", "dmca_notice", "--element", "i")
    assert conn.execute("SELECT count(*) FROM legal_requests").fetchone() == (0,)


# ---- REQ-B2-22, REQ-C6-28: publisher requests with only their DMARC result -------------------------------------------


@pytest.mark.parametrize("scope", ["url_key", "host", "host_prefix", "outlet"])
@pytest.mark.parametrize("dmarc", ["pass", "fail", "none"])
def test_a_publisher_request_of_each_scope_is_entered_with_only_its_dmarc_result(
    cli: Cli, conn: Conn, scope: str, dmarc: str
) -> None:
    effect = "crawl_blocked" if scope == "outlet" else "remove"
    request_id = cli.publisher(dmarc, domain="News.Gazette.Example.", scope=scope, effect=effect)
    row = _request(conn, request_id)
    assert row["state"] == ("received" if dmarc == "pass" else "needs_info")
    assert row["statements"] == {"scope": scope, "effect": effect}
    verification = row["verification"]
    assert (verification["method"], verification["domain"], verification["dmarc"]) == (
        "dmarc", "news.gazette.example", dmarc,
    )  # fmt: skip
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", verification["checked_at"])
    [(_, _, _, _, new)] = _decisions(conn, request_id)
    assert new["missing"] == ([] if dmarc == "pass" else ["dmarc"])


@pytest.mark.parametrize("dmarc", ["fail", "none"])
def test_a_request_without_a_dmarc_pass_stays_in_needs_info_until_a_pass_is_recorded(
    cli: Cli, conn: Conn, dmarc: str
) -> None:
    request_id = cli.publisher(dmarc)
    code, _, err = cli.state(request_id, "received")
    assert code == 1 and "still missing dmarc" in err
    code, _, err = cli.state(request_id, "received", "--dmarc", dmarc)
    assert code == 1 and "still missing dmarc" in err
    assert _request(conn, request_id)["state"] == "needs_info"
    assert len(_decisions(conn, request_id)) == 1  # nothing written by the refusals
    code, _, err = cli.state(request_id, "received", "--dmarc", "pass")
    assert code == 0, err
    row = _request(conn, request_id)
    assert (row["state"], row["verification"]["dmarc"]) == ("received", "pass")


@pytest.mark.parametrize(
    "argv",
    [
        ("--scope", "host", "--effect", "remove", "--dmarc", "pass"),  # no domain
        ("--domain", "not a domain", "--scope", "host", "--effect", "remove", "--dmarc", "pass"),
        ("--domain", GAZETTE, "--effect", "remove", "--dmarc", "pass"),  # no scope
        ("--domain", GAZETTE, "--scope", "host", "--dmarc", "pass"),  # no effect
        ("--domain", GAZETTE, "--scope", "host", "--effect", "remove"),  # no DMARC result
    ],
)
def test_an_incomplete_publisher_entry_is_refused(cli: Cli, conn: Conn, argv: tuple[str, ...]) -> None:
    cli.refused("legal", "add", "--kind", "publisher_request", *argv)
    assert conn.execute("SELECT count(*) FROM legal_requests").fetchone() == (0,)


@pytest.mark.parametrize(
    ("kind", "argv"),
    [
        ("other", ("--dmarc", "pass", "--domain", GAZETTE)),
        ("dmca_notice", ("--url", URL, "--element", "i", "--dmarc", "pass")),
        ("privacy_request", ("--scope", "host", "--effect", "remove")),
        ("publisher_request", ("--domain", GAZETTE, "--scope", "host", "--effect", "remove", "--dmarc", "pass",
                               "--element", "i")),
    ],
)  # fmt: skip
def test_a_checklist_flag_of_another_kind_is_refused_not_dropped(
    cli: Cli, conn: Conn, kind: str, argv: tuple[str, ...]
) -> None:
    """§8.10's table: ``legal add`` asks each kind for its own checklist. A DMARC result, a scope or an element given
    for another kind is refused (``es.shell.legal`` refuses a verification on any kind but a publisher request), so a
    wrong ``--kind`` is not entered with what the operator recorded silently dropped."""
    cli.refused("legal", "add", "--kind", kind, *argv)
    assert conn.execute("SELECT count(*) FROM legal_requests").fetchone() == (0,)


def test_dmarc_and_elements_apply_only_to_their_kinds(cli: Cli) -> None:
    other, _, _ = cli.add("other")
    code, _, err = cli.state(other, "needs_info")
    assert code == 0, err
    code, _, err = cli.state(other, "received", "--dmarc", "pass")
    assert code == 1 and "--dmarc applies to a publisher request" in err
    code, _, err = cli.state(other, "received", "--element", "i")
    assert code == 1 and "--element applies to a DMCA notice" in err


# ---- REQ-C6-28: the other kinds -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "argv"),
    [
        ("privacy_request", ("--url", "https://gazette.example/n", "--notes", "a minor is named",
                             "--name", "Requester Example", "--email", "person@example.invalid")),
        ("ai_output_report", ("--url", "https://gazette.example/a", "--notes", "the summary misstates a date")),
        ("ai_output_report", ("--notes", "req_01900000-0000-7000-8000-000000000001: a wrong figure")),
        ("other", ("--org", "Example Court", "--notes", "a legal order", "--url", "https://tribune.test/t")),
    ],
)  # fmt: skip
def test_the_other_kinds_are_received_complete(cli: Cli, conn: Conn, kind: str, argv: tuple[str, ...]) -> None:
    request_id, out, _ = cli.add(kind, *argv)
    assert out.splitlines() == [f"request {request_id}  {kind}  received"]
    row = _request(conn, request_id)
    assert (row["kind"], row["state"], row["verification"]) == (kind, "received", {})
    assert row["target_urls"] == [argv[i + 1] for i, a in enumerate(argv) if a == "--url"]
    [(_, _, _, _, new)] = _decisions(conn, request_id)
    assert new == {"state": "received", "kind": kind, "missing": []}
    # §2.9 "Audit": ids, kinds and states, never requester details or URLs.
    audit_text = str(_decisions(conn, request_id))
    for value in (*argv[1::2], "example.invalid"):
        assert value not in audit_text


# ---- §2.9 "States": the transitions, each an operator decision with its audit row ----------------------------------


def test_the_transitions_write_their_decision_rows_and_closed_is_final(cli: Cli, conn: Conn) -> None:
    request_id, _, _ = cli.add("other", "--notes", "x")
    assert cli.state(request_id, "accepted")[0] == 0
    assert _request(conn, request_id)["closed_at"] is None
    assert cli.state(request_id, "received")[0] == 1  # accepted -> received is not a transition
    assert cli.state(request_id, "closed")[0] == 0
    row = _request(conn, request_id)
    assert row["state"] == "closed" and row["closed_at"] is not None
    for state in ("received", "needs_info", "accepted", "rejected", "closed"):
        code, _, err = cli.state(request_id, state)
        assert code == 1 and "closed cannot become" in err, state
    assert _request(conn, request_id)["closed_at"] == row["closed_at"]
    decisions = [(old, new) for _, action, _, old, new in _decisions(conn, request_id) if old is not None]
    assert decisions == [
        ({"state": "received"}, {"state": "accepted", "reason": "operator decision"}),
        ({"state": "accepted"}, {"state": "closed", "reason": "operator decision"}),
    ]


def test_needs_info_may_be_decided_and_rejected_closes(cli: Cli, conn: Conn) -> None:
    needs, _ = cli.dmca(("i",))
    assert cli.state(needs, "accepted")[0] == 0
    assert _request(conn, needs)["state"] == "accepted"
    other, _, _ = cli.add("other")
    assert cli.state(other, "closed")[0] == 1  # received -> closed skips the decision
    assert cli.state(other, "rejected")[0] == 0
    assert cli.state(other, "closed")[0] == 0
    assert _request(conn, other)["closed_at"] is not None
    actions = {a for _, a, _, _, _ in _decisions(conn, other)}
    assert actions == {"legal.decide"}


def test_a_missing_element_that_arrives_returns_the_notice_to_received(cli: Cli, conn: Conn) -> None:
    request_id, _ = cli.dmca(("ii", "iii", "iv", "v", "vi"))
    code, _, err = cli.state(request_id, "received")
    assert code == 1 and "still missing i" in err
    assert cli.state(request_id, "received", "--element", "i")[0] == 0
    row = _request(conn, request_id)
    assert row["state"] == "received" and row["statements"]["elements"] == dict.fromkeys(ALL, True)


def test_a_decision_needs_a_reason(cli: Cli) -> None:
    request_id, _, _ = cli.add("other")
    with pytest.raises(SystemExit) as exit_info:
        admin.main(["legal", "state", request_id, "accepted"])
    assert exit_info.value.code == 2
    code, _, err = cli("legal", "state", request_id, "accepted", "--reason", "  ")
    assert code == 1 and "--reason" in err


# ---- §8.10: request text escaped wherever the operator reads it ----------------------------------------------------


def test_list_and_show_escape_requester_text_and_show_the_due_reply(cli: Cli, conn: Conn) -> None:
    hostile = "Requester\x1b[31mExample\x1b[0m\x07"
    request_id, _ = cli.dmca(("ii", "iii", "iv", "v", "vi"), "--name", hostile, "--email", "who@example.invalid",
                             "--notes", "line one\nline two\x1b]0;title\x07")  # fmt: skip
    out, _ = cli.ok("legal", "show", request_id)
    assert "\x1b" not in out and "\x07" not in out
    assert "name: Requester\\x1b[31mExample\\x1b[0m\\x07" in out
    assert "email: who@example.invalid" in out
    assert "notes: line one\nline two\\x1b]0;title\\x07" in out
    assert f"url: {URL}" in out
    assert f"the one reply is due by {DUE.isoformat()}:" in out
    filled = REPLY_TEMPLATE.splitlines()[-1]  # the signature line stays for the operator to sign
    assert f"Subject: Your notice {request_id}: elements missing" in out and filled in out
    assert DMCA_ELEMENTS["i"] in out
    listed, _ = cli.ok("legal", "list")
    assert listed.splitlines() == [
        f"{request_id}  dmca_notice  needs_info  2026-12-18 15:00Z  reply due {DUE.isoformat()}, NOT SENT"
    ]
    cli.ok("legal", "replied", request_id)
    out, _ = cli.ok("legal", "show", request_id)
    assert "the one reply is due" not in out and "Subject:" not in out
    sent = _request(conn, request_id)["statements"]["reply_sent_at"]
    listed, _ = cli.ok("legal", "list")
    assert listed.strip().endswith(f"reply due {DUE.isoformat()}, sent {sent}")


def test_a_one_line_field_cannot_fake_another_line_of_show(cli: Cli, conn: Conn) -> None:
    """§8.10: a name, an address, an organisation or a URL prints on one line, its newline escaped, so it cannot
    imitate the ``verification:`` line; only ``notes`` keeps its newlines."""
    forged = 'verification: {"dmarc": "pass", "domain": "gazette.example"}'
    request_id, _, _ = cli.add("other", "--name", f"Requester Example\n{forged}", "--org", f"Example Org\n{forged}",
                               "--email", f"x@example.invalid\n{forged}", "--url", f"https://tribune.test/t\n{forged}",
                               "--notes", "first\nsecond")  # fmt: skip
    out, _ = cli.ok("legal", "show", request_id)
    lines = out.splitlines()
    assert [line for line in lines if line.startswith("verification:")] == ["verification: {}"]
    assert f"name: Requester Example\\n{forged}" in lines
    assert f"org: Example Org\\n{forged}" in lines
    assert f"email: x@example.invalid\\n{forged}" in lines
    assert f"url: https://tribune.test/t\\n{forged}" in lines
    assert "notes: first" in lines and "second" in lines
    assert _request(conn, request_id)["requester_name"] == f"Requester Example\n{forged}"  # stored as received


def test_list_open_leaves_out_closed_requests(cli: Cli) -> None:
    assert cli.ok("legal", "list")[0].strip() == "no legal requests"
    kept, _, _ = cli.add("other")
    closed, _, _ = cli.add("other")
    cli.state(closed, "rejected")
    cli.state(closed, "closed")
    every = cli.ok("legal", "list")[0]
    assert kept in every and closed in every
    open_only = cli.ok("legal", "list", "--open")[0]
    assert kept in open_only and closed not in open_only


# ---- REQ-B2-22, REQ-C6-28: a citing suppression -------------------------------------------------------------------


def _apply(db: Database, scope: Scope, effect: Effect, basis: Basis, request_ref: str | None) -> Applied:
    async def body() -> Applied:
        async with await connect(db.dsn_as("es_api")) as aconn:
            return await apply_suppression(aconn, Suppression(scope, effect, basis, "test-operator", "cited",
                                                              request_ref))  # fmt: skip

    result: Applied = run(body())
    return result


def _suppressions(conn: Conn) -> int:
    row = conn.execute("SELECT count(*) FROM suppressions").fetchone()
    assert row is not None
    return int(row[0])


def test_a_suppression_citing_a_publisher_request_acts_only_with_a_dmarc_pass_inside_its_domain(
    db: Database, cli: Cli, conn: Conn
) -> None:
    passed = cli.publisher("pass")
    failed = cli.publisher("fail")
    pending = cli.publisher("pass")  # received, never decided
    _accepted(cli, passed)
    _accepted(cli, failed)  # needs_info -> accepted by a decision; its citation is still refused

    for ref, scope, message in [
        (failed, Scope.host(GAZETTE), "no DMARC pass"),
        (passed, Scope.host("tribune.test"), "outside its verified domain"),
        (passed, Scope.host("evilgazette.example"), "outside its verified domain"),
        (passed, Scope.url("tribune.test/t"), "outside its verified domain"),
        (pending, Scope.host(GAZETTE), "only an accepted request"),
        ("01900000-0000-7000-8000-000000000000", Scope.host(GAZETTE), "no legal request"),
    ]:
        with pytest.raises(SuppressionError, match=message):
            _apply(db, scope, Effect.AI_OFF, Basis.PUBLISHER_REQUEST, ref)
    with pytest.raises(SuppressionError, match="is cited with basis"):
        _apply(db, Scope.host(GAZETTE), Effect.AI_OFF, Basis.DMCA_NOTICE, passed)
    assert _suppressions(conn) == 0
    assert _request(conn, passed)["suppression_ids"] == []

    first = _apply(db, Scope.host("news.gazette.example"), Effect.AI_OFF, Basis.PUBLISHER_REQUEST, passed)
    second = _apply(db, Scope.host_prefix(GAZETTE, "/politics"), Effect.AI_OFF, Basis.PUBLISHER_REQUEST, passed)
    assert _request(conn, passed)["suppression_ids"] == [first.suppression_id, second.suppression_id]
    row = conn.execute("SELECT request_ref FROM suppressions WHERE suppression_id = %s",
                       [first.suppression_id]).fetchone()  # fmt: skip
    assert row == (passed,)


def test_a_suppression_citing_a_publisher_request_does_only_the_effect_it_recorded(
    db: Database, cli: Cli, conn: Conn
) -> None:
    """§2.9 "Effects available": a publisher request that recorded ``ai_off`` is not cited for ``remove``."""
    ai_off = cli.publisher("pass", effect="ai_off")
    remove = cli.publisher("pass", effect="remove", scope="host_prefix")
    _accepted(cli, ai_off)
    _accepted(cli, remove)
    for ref, effect, recorded in ((ai_off, Effect.REMOVE, "ai_off"), (ai_off, Effect.BLURB_OFF, "ai_off"),
                                  (remove, Effect.AI_OFF, "remove")):  # fmt: skip
        with pytest.raises(SuppressionError, match=f"asks for {recorded}, not {effect.value}"):
            _apply(db, Scope.host(GAZETTE), effect, Basis.PUBLISHER_REQUEST, ref)
    assert _suppressions(conn) == 0
    applied = _apply(db, Scope.host_prefix(GAZETTE, "/politics"), Effect.REMOVE, Basis.PUBLISHER_REQUEST, remove)
    assert _request(conn, remove)["suppression_ids"] == [applied.suppression_id]
    assert _request(conn, ai_off)["suppression_ids"] == []


def test_a_suppression_citing_an_ai_output_report_turns_ai_off_and_never_removes(
    db: Database, cli: Cli, conn: Conn
) -> None:
    report, _, _ = cli.add("ai_output_report", "--url", URL, "--notes", "the summary misstates a date")
    _accepted(cli, report)
    for effect in (Effect.REMOVE, Effect.BLURB_OFF):
        with pytest.raises(SuppressionError, match=f"not {effect.value}"):
            _apply(db, Scope.host(GAZETTE), effect, Basis.POLICY, report)
    assert _suppressions(conn) == 0
    applied = _apply(db, Scope.host(GAZETTE), Effect.AI_OFF, Basis.POLICY, report)
    assert _request(conn, report)["suppression_ids"] == [applied.suppression_id]


def test_a_suppression_citing_a_privacy_request_only_removes(db: Database, cli: Cli, conn: Conn) -> None:
    privacy, _, _ = cli.add("privacy_request", "--url", URL, "--notes", "a minor is named")
    _accepted(cli, privacy)
    with pytest.raises(SuppressionError, match="asks for remove, not ai_off"):
        _apply(db, Scope.url("gazette.example/politics/a"), Effect.AI_OFF, Basis.PRIVACY_REQUEST, privacy)
    assert _suppressions(conn) == 0
    applied = _apply(db, Scope.url("gazette.example/politics/a"), Effect.REMOVE, Basis.PRIVACY_REQUEST, privacy)
    assert _request(conn, privacy)["suppression_ids"] == [applied.suppression_id]


def test_a_suppression_citing_a_dmca_notice_removes_only_the_urls_it_lists(db: Database, cli: Cli, conn: Conn) -> None:
    request_id, _ = cli.dmca(ALL)
    _accepted(cli, request_id)
    listed = default_canonicalizer().canonicalize(URL).url_key
    with pytest.raises(SuppressionError, match="removes only the URLs it lists"):
        _apply(db, Scope.url("gazette.example/politics/other"), Effect.REMOVE, Basis.DMCA_NOTICE, request_id)
    with pytest.raises(SuppressionError, match="removes only the URLs it lists"):
        _apply(db, Scope.url(listed), Effect.AI_OFF, Basis.DMCA_NOTICE, request_id)
    with pytest.raises(SuppressionError, match="removes only the URLs it lists"):
        _apply(db, Scope.host(GAZETTE), Effect.REMOVE, Basis.DMCA_NOTICE, request_id)
    assert _suppressions(conn) == 0
    applied = _apply(db, Scope.url(listed), Effect.REMOVE, Basis.DMCA_NOTICE, request_id)
    assert _request(conn, request_id)["suppression_ids"] == [applied.suppression_id]


# ---- REQ-B2-22, REQ-C6-28: outlet flag --request --------------------------------------------------------------------


@pytest.fixture
def registry(db: Database) -> None:
    async def load() -> None:
        async with await connect(db.dsn) as aconn:
            await loader.load_registry(aconn, fixture_registry(), actor="test")

    run(load())


def _flags(conn: Conn) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT domain, crawl_blocked, summary_disabled, blurb_off FROM outlets ORDER BY domain"
    ).fetchall()


def test_outlet_flag_citing_a_request_is_refused_outside_the_domain_or_without_a_dmarc_pass(
    cli: Cli, conn: Conn, registry: None
) -> None:
    passed = cli.publisher("pass", effect="crawl_blocked", scope="outlet")
    failed = cli.publisher("none", effect="crawl_blocked", scope="outlet")
    dmca, _ = cli.dmca(ALL)
    for ref in (passed, failed, dmca):
        _accepted(cli, ref)
    before = _flags(conn)
    flag = ("outlet", "flag")
    assert "outside its verified domain" in cli.refused(*flag, "tribune.test", "crawl_blocked", "on", "--reason", "x",
                                                         "--request", passed)  # fmt: skip
    assert "no DMARC pass" in cli.refused(*flag, GAZETTE, "crawl_blocked", "on", "--reason", "x", "--request", failed)
    assert "not on an outlet flag" in cli.refused(*flag, GAZETTE, "summary_disabled", "on", "--reason", "x",
                                                  "--request", dmca)  # fmt: skip
    assert _flags(conn) == before
    _, err = cli.ok(*flag, GAZETTE, "crawl_blocked", "on", "--reason", "publisher request", "--request", passed)
    assert f"outlet {GAZETTE}: crawl_blocked on" in err
    row = conn.execute("SELECT crawl_blocked FROM outlets WHERE domain = %s", [GAZETTE]).fetchone()
    assert row == (True,)
    audit = conn.execute(
        "SELECT new_value FROM audit_log WHERE action = 'outlet.rights' AND object_id = %s "
        "AND new_value ? 'request_ref'",
        [GAZETTE],
    ).fetchall()
    assert audit == [({"crawl_blocked": True, "reason": "publisher request", "request_ref": passed},)]


def test_outlet_flag_does_only_what_the_cited_request_asked_for(cli: Cli, conn: Conn, registry: None) -> None:
    """§2.9 "Effects available": a publisher request that recorded ``ai_off`` does not block the outlet; an AI-output
    report turns summaries off and nothing else."""
    ai_off = cli.publisher("pass", effect="ai_off")
    report, _, _ = cli.add("ai_output_report", "--url", URL)
    for ref in (ai_off, report):
        _accepted(cli, ref)
    before = _flags(conn)
    flag = ("outlet", "flag", GAZETTE)
    assert "asks for ai_off, not crawl_blocked" in cli.refused(*flag, "crawl_blocked", "on", "--reason", "x",
                                                               "--request", ai_off)  # fmt: skip
    assert "asks for ai_off, not summary_disabled" in cli.refused(*flag, "summary_disabled", "on", "--reason", "x",
                                                                  "--request", ai_off)  # fmt: skip
    for name in ("crawl_blocked", "blurb_off"):
        assert f"not {name}" in cli.refused(*flag, name, "on", "--reason", "x", "--request", report)
    assert _flags(conn) == before
    cli.ok(*flag, "summary_disabled", "on", "--reason", "AI-output report", "--request", report)
    row = conn.execute("SELECT summary_disabled FROM outlets WHERE domain = %s", [GAZETTE]).fetchone()
    assert row == (True,)


# ---- REQ-C6-28: the retention clock (§3.6.1: 3 years after close) ---------------------------------------------------


def test_retention_monthly_deletes_requests_closed_more_than_3_years_ago_and_keeps_the_rest(
    db: Database, conn: Conn
) -> None:
    assert LEGAL_YEARS == 3
    ids = {}
    for name, state, received, closed in [
        ("old-closed", "closed", "4 years", "3 years 1 day"),
        ("young-closed", "closed", "4 years", "3 years -1 day"),
        ("old-open", "accepted", "5 years", None),
        ("old-needs-info", "needs_info", "5 years", None),
    ]:
        row = conn.execute(
            "INSERT INTO legal_requests (request_id, kind, state, received_at, closed_at, requester_email) "
            "VALUES (uuidv7(), 'other', %s, now() - %s::interval, now() - %s::interval, 'x@example.invalid') "
            "RETURNING request_id",
            [state, received, closed],
        ).fetchone()
        assert row is not None
        ids[name] = row[0]

    async def body() -> None:
        async with job(as_worker(db.dsn), "retention_monthly", "retention_monthly:legal") as ctx:
            await retention_monthly(ctx)
            assert ctx.finished

    asyncio.run(body())
    left = {r[0] for r in conn.execute("SELECT request_id FROM legal_requests")}
    assert left == {ids["young-closed"], ids["old-open"], ids["old-needs-info"]}


# ---- REQ-C6-27: the launch check fails while HUMAN-H13 or HUMAN-H14 is open ---------------------------------------


def test_the_launch_check_fails_on_a_migrated_database_with_nothing_published(
    db: Database, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
    assert legal_pages.main(["launch-check"]) == 1
    err = capfd.readouterr().err
    assert "HUMAN-H13" in err and "HUMAN-H14" in err
    assert err.strip().endswith("launch-check: FAIL")
    for doc in ("terms", "acceptable-use", "privacy"):
        assert f"launch-check: {doc}: no version in force with a file" in err


def test_the_launch_check_reports_an_unreachable_database(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ES_DATABASE_URL", "postgresql://es_api@127.0.0.1:1/none?connect_timeout=1")
    assert legal_pages.main(["launch-check"]) == 1
    assert "launch-check:" in capfd.readouterr().err


def test_ids_are_uuids(cli: Cli) -> None:
    request_id, _, _ = cli.add("other")
    assert UUID(request_id).version == 7
