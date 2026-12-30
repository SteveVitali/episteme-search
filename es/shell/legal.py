"""Notices, publisher requests and AI-output reports: intake by email, entered by the operator (spec Part 02 §2.9;
Part 08 §8.10, §8.12; REQ-B2-21, REQ-B2-22, REQ-B2-36, REQ-C6-28; M4b.4, ADR-070).

Nothing here sends mail (I-14; Q-91, Q-92): the operator reads each demand against the checklist of its kind and enters
it with ``es-admin legal add``, one ``legal_requests`` row.

- **Checklists.** A ``dmca_notice`` keeps the six elements of §512(c)(3)(A) in ``statements.elements``; a
  ``publisher_request`` keeps the domain, scope and effect wanted, and ``verification`` the DMARC result of its email,
  the only proof for every scope (Q-91). A missing element or a DMARC result other than ``pass`` puts the request in
  ``needs_info``.
- **The one reply** (Q-92): a DMCA notice that lacks an element but carries (ii), (iii) and (iv) gets the fixed reply,
  due ``REPLY_BUSINESS_DAYS`` business days after it arrived; ``legal add`` prints its date and the missing lines, and
  ``legal replied`` records in ``statements`` when it was sent, once, and only when it was due.
- **States** (§2.9's table): ``received`` → ``needs_info`` → ``received``; ``received`` or ``needs_info`` → ``accepted``
  or ``rejected`` by an operator decision only; ``accepted`` or ``rejected`` → ``closed`` (``closed_at``). Each
  transition writes ``legal.decide`` with the old and new state.
- **Citations.** A suppression, a lift or an ``outlet flag --request`` that cites a request (``request_ref``) names an
  ``accepted`` row; a ``publisher_request`` needs a DMARC pass and a scope inside the domain ``verification`` records,
  and a ``dmca_notice`` only removes the URLs it lists (``check_citation``).

Request text is never shown publicly; ``escape`` makes it safe wherever the operator reads it (a terminal), and the
audit rows carry ids, kinds and states, never requester details or URLs (§2.9 "Audit").
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from es.db.audit import write_audit

__all__ = [
    "DMCA_ELEMENTS",
    "REPLY_BUSINESS_DAYS",
    "REPLY_TEMPLATE",
    "TRANSITIONS",
    "AddedRequest",
    "CitedRequest",
    "Dmarc",
    "LegalError",
    "LegalKind",
    "LegalState",
    "add_request",
    "check_citation",
    "cited_request",
    "dmca_missing",
    "escape",
    "in_domain",
    "list_requests",
    "mark_replied",
    "missing_lines",
    "record_citation",
    "reply_due",
    "reply_due_date",
    "reply_text",
    "set_state",
    "show_request",
]

type AsyncConn = psycopg.AsyncConnection[Any]


class LegalError(ValueError):
    """A legal command or citation refused: nothing was written."""


class LegalKind(StrEnum):
    DMCA = "dmca_notice"
    PUBLISHER = "publisher_request"
    AI_OUTPUT = "ai_output_report"
    PRIVACY = "privacy_request"
    OTHER = "other"


class LegalState(StrEnum):
    RECEIVED = "received"
    NEEDS_INFO = "needs_info"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CLOSED = "closed"


class Dmarc(StrEnum):
    PASS = "pass"  # noqa: S105 -- a DMARC result, not a credential
    FAIL = "fail"
    NONE = "none"


# §512(c)(3)(A)'s six elements in the words of /legal's list (Part 02 §2.9); the reply quotes them line by line.
DMCA_ELEMENTS: Final[Mapping[str, str]] = {
    "i": "(i) a signature",
    "ii": "(ii) the copyrighted work",
    "iii": "(iii) the material, with enough information to locate it",
    "iv": "(iv) contact information",
    "v": "(v) a good-faith statement",
    "vi": "(vi) a statement of accuracy under penalty of perjury and of authority to act",
}
_IDENTIFYING: Final = ("ii", "iii", "iv")  # the work, the material, a contact: the one reply needs all three (Q-92)
REPLY_BUSINESS_DAYS: Final = 2  # §2.9 "Targets": enter a demand, and send its reply, within 2 business days

# §2.9 "States"; the transitions are O1. Intake writes received or needs_info.
TRANSITIONS: Final[Mapping[LegalState, frozenset[LegalState]]] = {
    LegalState.RECEIVED: frozenset({LegalState.NEEDS_INFO, LegalState.ACCEPTED, LegalState.REJECTED}),
    LegalState.NEEDS_INFO: frozenset({LegalState.RECEIVED, LegalState.ACCEPTED, LegalState.REJECTED}),
    LegalState.ACCEPTED: frozenset({LegalState.CLOSED}),
    LegalState.REJECTED: frozenset({LegalState.CLOSED}),
    LegalState.CLOSED: frozenset(),
}
# The suppression basis a citing row must carry, by kind (§2.8's bases; §2.9's "Effects available").
_BASES: Final[Mapping[LegalKind, frozenset[str]]] = {
    LegalKind.DMCA: frozenset({"dmca_notice"}),
    LegalKind.PUBLISHER: frozenset({"publisher_request"}),
    LegalKind.PRIVACY: frozenset({"privacy_request"}),
    LegalKind.AI_OUTPUT: frozenset({"policy"}),
    LegalKind.OTHER: frozenset({"legal_order", "policy"}),
}
_DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")


def escape(text: str | None, *, lines: bool = False) -> str:
    """Requester text as the operator reads it on a terminal: every character that is not printable (control,
    format, separator; escape sequences and newlines included) is shown as its Python escape, so one field prints on
    one line and cannot imitate another. ``lines`` keeps the newlines of a free-text field (``notes``)."""
    if text is None:
        return ""
    return "".join(c if c.isprintable() or (lines and c == "\n") else c.encode("unicode_escape").decode("ascii")
                   for c in text)  # fmt: skip


def dmca_missing(elements: Mapping[str, bool]) -> list[str]:
    """The elements (``i`` to ``vi``) a notice lacks, in order."""
    return [e for e in DMCA_ELEMENTS if not elements.get(e)]


def reply_due(missing: Sequence[str]) -> bool:
    """Q-92: one reply when an element is missing and (ii), (iii) and (iv) are all present."""
    return bool(missing) and not set(missing) & set(_IDENTIFYING)


def reply_due_date(received_at: datetime) -> date:
    """``REPLY_BUSINESS_DAYS`` business days (Monday to Friday, UTC) after the day the demand arrived."""
    day, left = received_at.astimezone(UTC).date(), REPLY_BUSINESS_DAYS
    while left:
        day += timedelta(days=1)
        left -= day.weekday() < 5  # Saturday is 5
    return day


def missing_lines(missing: Sequence[str]) -> str:
    """The template's "one line for each missing element", in the words of the list."""
    return "\n".join(DMCA_ELEMENTS[e] for e in missing)


def in_domain(host: str, domain: str) -> bool:
    """``host`` is ``domain`` or one of its subdomains."""
    host, domain = host.lower().rstrip("."), domain.lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


def _domain(value: str) -> str:
    domain = value.strip().lower().rstrip(".")
    if not _DOMAIN.match(domain):
        raise LegalError(f"not a domain name: {escape(value)!r}")
    return domain


@dataclass(frozen=True, slots=True)
class AddedRequest:
    request_id: UUID
    kind: LegalKind
    state: LegalState
    received_at: datetime
    missing: tuple[str, ...]  # the DMCA elements missing, or ("dmarc",) for a publisher request without a pass
    reply_due_on: date | None  # the one reply's due date, when it is due


def _intake(kind: LegalKind, statements: Mapping[str, Any], verification: Mapping[str, Any]) -> tuple[str, ...]:
    """What the checklist of ``kind`` finds missing (empty: complete)."""
    if kind is LegalKind.DMCA:
        return tuple(dmca_missing(statements.get("elements", {})))
    if kind is LegalKind.PUBLISHER:
        return () if verification.get("dmarc") == Dmarc.PASS else ("dmarc",)
    return ()


def _checked(
    kind: LegalKind, target_urls: Sequence[str], statements: Mapping[str, Any], verification: Mapping[str, Any]
) -> None:
    if kind is LegalKind.DMCA and not target_urls:
        raise LegalError("a DMCA notice lists the URLs of the material (--url)")
    if kind is LegalKind.DMCA and set(statements.get("elements", {})) - set(DMCA_ELEMENTS):
        raise LegalError(f"DMCA elements are {', '.join(DMCA_ELEMENTS)}")
    if kind is LegalKind.PUBLISHER:
        if verification.get("method") != "dmarc" or verification.get("dmarc") not in set(Dmarc):
            raise LegalError("a publisher request records the DMARC result of its email (--dmarc pass|fail|none)")
        _domain(str(verification.get("domain", "")))
        if statements.get("scope") not in ("url_key", "host", "host_prefix", "outlet"):
            raise LegalError("a publisher request names its scope: url_key, host, host_prefix or outlet")
        if statements.get("effect") not in ("remove", "ai_off", "blurb_off", "crawl_blocked"):
            raise LegalError("a publisher request names its effect: remove, ai_off, blurb_off or crawl_blocked")
    if kind is not LegalKind.PUBLISHER and verification:
        raise LegalError("only a publisher request records a verification")


_INSERT = """INSERT INTO legal_requests (request_id, kind, state, received_at, requester_name, requester_email,
    requester_org, target_urls, statements, verification, notes)
VALUES (uuidv7(), %(kind)s, %(state)s, coalesce(%(received)s, now()), %(name)s, %(email)s, %(org)s, %(urls)s,
    %(statements)s, %(verification)s, %(notes)s)
RETURNING request_id, received_at"""


async def add_request(
    conn: AsyncConn, kind: LegalKind, *, actor: str, target_urls: Sequence[str] = (),
    statements: Mapping[str, Any] | None = None, verification: Mapping[str, Any] | None = None,
    requester: Mapping[str, str | None] | None = None, notes: str | None = None, received_at: datetime | None = None,
) -> AddedRequest:  # fmt: skip
    """``legal add``: one ``legal_requests`` row in ``received``, or ``needs_info`` when the checklist finds something
    missing; a due reply gets its date in ``statements.reply_due_on``. One transaction with its audit row."""
    statements, verification = dict(statements or {}), dict(verification or {})
    if kind is LegalKind.PUBLISHER and "domain" in verification:
        verification["domain"] = _domain(str(verification["domain"]))
    _checked(kind, target_urls, statements, verification)
    missing = _intake(kind, statements, verification)
    state = LegalState.NEEDS_INFO if missing else LegalState.RECEIVED
    who = dict(requester or {})
    async with conn.transaction():
        params = {
            "kind": kind.value, "state": state.value, "received": received_at, "name": who.get("name"),
            "email": who.get("email"), "org": who.get("org"), "urls": list(target_urls), "notes": notes,
            "statements": Jsonb(statements), "verification": Jsonb(verification),
        }  # fmt: skip
        row = await (await conn.execute(_INSERT, params)).fetchone()
        assert row is not None  # noqa: S101 -- RETURNING of a successful INSERT
        request_id, at = row[0], row[1]
        due = reply_due_date(at) if kind is LegalKind.DMCA and reply_due(missing) else None
        if due is not None:
            await conn.execute(
                "UPDATE legal_requests SET statements = statements || %s WHERE request_id = %s",
                [Jsonb({"reply_due_on": due.isoformat()}), request_id],
            )
        await write_audit(
            conn, actor=actor, action="legal.decide", object_kind="legal_request", object_id=str(request_id),
            old=None, new={"state": state.value, "kind": kind.value, "missing": list(missing)},
        )  # fmt: skip
    return AddedRequest(request_id, kind, state, at, missing, due)


async def _locked(conn: AsyncConn, request_id: UUID | str) -> dict[str, Any]:
    try:
        rid = request_id if isinstance(request_id, UUID) else UUID(str(request_id))
    except ValueError:
        raise LegalError(f"not a request id: {escape(str(request_id))!r}") from None
    async with conn.cursor(row_factory=dict_row) as cur:
        row = await (
            await cur.execute(
                "SELECT request_id, kind::text, state::text, received_at, target_urls, statements, verification, "
                "suppression_ids FROM legal_requests WHERE request_id = %s FOR UPDATE",
                [rid],
            )
        ).fetchone()
    if row is None:
        raise LegalError(f"no legal request {rid}")
    return row


async def set_state(
    conn: AsyncConn, request_id: UUID | str, new: LegalState, *, actor: str, reason: str,
    elements: Sequence[str] = (), dmarc: Dmarc | None = None,
) -> tuple[LegalState, LegalState]:  # fmt: skip
    """``legal state <id> <state>``: one transition of §2.9's table with its ``legal.decide`` row. Moving back to
    ``received`` records the part that arrived (``elements``, ``dmarc``) and needs the checklist complete."""
    if not reason.strip():
        raise LegalError("a decision takes --reason")
    async with conn.transaction():
        row = await _locked(conn, request_id)
        old, kind = LegalState(row["state"]), LegalKind(row["kind"])
        if new not in TRANSITIONS[old]:
            raise LegalError(f"{row['request_id']}: {old} cannot become {new}")
        statements, verification = dict(row["statements"]), dict(row["verification"])
        if elements:
            if kind is not LegalKind.DMCA or set(elements) - set(DMCA_ELEMENTS):
                raise LegalError(f"--element applies to a DMCA notice: one of {', '.join(DMCA_ELEMENTS)}")
            statements["elements"] = statements.get("elements", {}) | dict.fromkeys(elements, True)
        if dmarc is not None:
            if kind is not LegalKind.PUBLISHER:
                raise LegalError("--dmarc applies to a publisher request")
            verification["dmarc"] = dmarc.value
        missing = _intake(kind, statements, verification)
        if new is LegalState.RECEIVED and missing:
            raise LegalError(f"{row['request_id']}: still missing {', '.join(missing)}")
        await conn.execute(
            "UPDATE legal_requests SET state = %s, statements = %s, verification = %s, "
            "closed_at = CASE WHEN %s = 'closed' THEN now() END WHERE request_id = %s",
            [new.value, Jsonb(statements), Jsonb(verification), new.value, row["request_id"]],
        )
        await write_audit(
            conn, actor=actor, action="legal.decide", object_kind="legal_request", object_id=str(row["request_id"]),
            old={"state": old.value}, new={"state": new.value, "reason": reason.strip()},
        )  # fmt: skip
    return old, new


async def mark_replied(conn: AsyncConn, request_id: UUID | str, *, actor: str) -> datetime:
    """``legal replied <id>``: the time the one reply was sent, recorded once, on a notice that was due one."""
    async with conn.transaction():
        row = await _locked(conn, request_id)
        statements = dict(row["statements"])
        if row["kind"] != LegalKind.DMCA or "reply_due_on" not in statements:
            raise LegalError(f"{row['request_id']}: no reply is due on this request")
        if statements.get("reply_sent_at"):
            raise LegalError(f"{row['request_id']}: the reply was recorded at {statements['reply_sent_at']}")
        at = await (await conn.execute("SELECT now()")).fetchone()
        assert at is not None  # noqa: S101 -- a SELECT without FROM
        sent: datetime = at[0].astimezone(UTC)
        statements["reply_sent_at"] = sent.strftime("%Y-%m-%dT%H:%M:%SZ")
        await conn.execute(
            "UPDATE legal_requests SET statements = %s WHERE request_id = %s", [Jsonb(statements), row["request_id"]]
        )
        await write_audit(
            conn, actor=actor, action="legal.replied", object_kind="legal_request", object_id=str(row["request_id"]),
            new={"reply_sent_at": statements["reply_sent_at"]},
        )  # fmt: skip
    return sent


# §2.9's reply, byte for byte, with the last line §2.9 gives while no designated agent is registered (Q-112: while
# config/ops.toml's dmca_registered is empty); the agent's line returns with the registration. RB-12 holds the same
# block; a documentation test compares both with the spec's template and its pre-entity line.
REPLY_TEMPLATE: Final = """Subject: Your notice <request id>: elements missing

We received your notice on <date received, UTC>. It does not contain every element that 17 U.S.C. §512(c)(3)(A)
requires. Missing:

<one line for each missing element, in the words of the list (i) to (vi) on our legal page>

To complete it, reply to this message with the missing elements. We take no action on the notice until then.

<the operator's name>, operator of Episteme search"""


def reply_text(request_id: UUID, received_at: datetime, missing: Sequence[str]) -> str:
    """The one reply with its request-specific parts filled; the signature line stays for the operator to sign."""
    return (
        REPLY_TEMPLATE.replace("<request id>", str(request_id))
        .replace("<date received, UTC>", received_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC"))
        .replace("<one line for each missing element, in the words of the list (i) to (vi) on our legal page>",
                 missing_lines(missing))
    )  # fmt: skip


_LIST = """SELECT request_id, kind::text, state::text, received_at, statements->>'reply_due_on',
       statements->>'reply_sent_at' FROM legal_requests {where} ORDER BY received_at DESC, request_id"""


async def list_requests(conn: AsyncConn, *, open_only: bool = False) -> list[str]:
    """``legal list``: one line per request, newest first (ids, kinds, states and dates only)."""
    where = "WHERE state <> 'closed'" if open_only else ""
    rows = await (await conn.execute(_LIST.format(where=where))).fetchall()
    lines = []
    for request_id, kind, state, at, due, sent in rows:
        reply = f"  reply due {due}" + (f", sent {sent}" if sent else ", NOT SENT") if due else ""
        lines.append(f"{request_id}  {kind}  {state}  {at.astimezone(UTC):%Y-%m-%d %H:%M}Z{reply}")
    return lines or ["no legal requests"]


async def show_request(conn: AsyncConn, request_id: str) -> list[str]:
    """``legal show <id>``: every field, requester text escaped (§8.10), and the one reply when it is due and not
    yet sent."""
    try:
        rid = UUID(request_id)
    except ValueError:
        raise LegalError(f"not a request id: {escape(request_id)!r}") from None
    async with conn.cursor(row_factory=dict_row) as cur:
        row = await (await cur.execute("SELECT *, kind::text AS kind, state::text AS state FROM legal_requests "
                                       "WHERE request_id = %s", [rid])).fetchone()  # fmt: skip
    if row is None:
        raise LegalError(f"no legal request {rid}")
    lines = [
        f"request {row['request_id']}  {row['kind']}  {row['state']}",
        f"received {row['received_at'].astimezone(UTC):%Y-%m-%d %H:%M:%S}Z"
        + (f"  closed {row['closed_at'].astimezone(UTC):%Y-%m-%d %H:%M:%S}Z" if row["closed_at"] else ""),
    ]
    for name in ("requester_name", "requester_email", "requester_org"):
        if row[name]:
            lines.append(f"{name.removeprefix('requester_')}: {escape(row[name])}")
    lines += [f"url: {escape(u)}" for u in row["target_urls"]]
    lines += [f"statements: {escape(json.dumps(row['statements'], sort_keys=True))}",
              f"verification: {escape(json.dumps(row['verification'], sort_keys=True))}"]  # fmt: skip
    if row["notes"]:
        lines.append(f"notes: {escape(row['notes'], lines=True)}")
    lines += [f"suppression: {s}" for s in row["suppression_ids"]]
    statements = row["statements"]
    if row["kind"] == LegalKind.DMCA and statements.get("reply_due_on") and not statements.get("reply_sent_at"):
        missing = dmca_missing(statements.get("elements", {}))
        lines += [f"the one reply is due by {statements['reply_due_on']}:", "",
                  reply_text(row["request_id"], row["received_at"], missing)]  # fmt: skip
    return lines


@dataclass(frozen=True, slots=True)
class CitedRequest:
    request_id: UUID
    kind: LegalKind
    state: LegalState
    target_urls: tuple[str, ...]
    verification: Mapping[str, Any]
    statements: Mapping[str, Any] = field(default_factory=dict)


async def cited_request(conn: AsyncConn, request_ref: str) -> CitedRequest:
    """The ``legal_requests`` row a ``request_ref`` names, locked for the citing transaction."""
    row = await _locked(conn, request_ref)
    return CitedRequest(row["request_id"], LegalKind(row["kind"]), LegalState(row["state"]),
                        tuple(row["target_urls"]), dict(row["verification"]), dict(row["statements"]))  # fmt: skip


def check_citation(
    request: CitedRequest, *, hosts: Sequence[str], basis: str | None = None, effect: str | None = None,
    url_keys: Sequence[str] | None = None, target_keys: Sequence[str] = (), flag: str | None = None,
) -> None:  # fmt: skip
    """§8.10's citation rule (REQ-B2-22, REQ-C6-28): the request was ``accepted`` (decisions write suppressions); a
    ``publisher_request`` has a DMARC pass and every host in scope lies inside its recorded domain; the basis matches
    the kind; a ``dmca_notice`` removes only URLs it lists (``url_keys`` of the scope, ``target_keys`` of its URLs);
    an outlet ``flag`` is not what a DMCA notice or a privacy request can ask for (§2.9's "Effects available")."""
    if request.state is not LegalState.ACCEPTED:
        raise LegalError(f"request {request.request_id} is {request.state}: only an accepted request is acted on")
    if flag is not None and request.kind in (LegalKind.DMCA, LegalKind.PRIVACY):
        raise LegalError(f"a {request.kind} acts on the documents it names, not on an outlet flag")
    if basis is not None and basis not in _BASES[request.kind]:
        raise LegalError(f"a {request.kind} is cited with basis {' or '.join(sorted(_BASES[request.kind]))}")
    if request.kind is LegalKind.PUBLISHER:
        if request.verification.get("dmarc") != Dmarc.PASS:
            raise LegalError(f"request {request.request_id}: its email has no DMARC pass (Q-91)")
        domain = str(request.verification.get("domain", ""))
        outside = [h for h in hosts if not (domain and in_domain(h, domain))]
        if outside or not hosts:
            raise LegalError(f"request {request.request_id}: the scope lies outside its verified domain {domain}")
    _check_effect(request, effect, flag)
    dmca = request.kind is LegalKind.DMCA and basis is not None
    if dmca and (effect != "remove" or not url_keys or not set(url_keys) <= set(target_keys)):
        raise LegalError(f"request {request.request_id}: a DMCA notice removes only the URLs it lists")


# §2.9's "Effects available" by kind, for a suppression's effect and an outlet flag (DMCA: below, with its URLs).
_EFFECTS: Final[Mapping[LegalKind, frozenset[str]]] = {
    LegalKind.PRIVACY: frozenset({"remove"}),
    LegalKind.AI_OUTPUT: frozenset({"ai_off", "summary_disabled"}),
}


def _check_effect(request: CitedRequest, effect: str | None, flag: str | None) -> None:
    """A citing action does only what the demand may ask for: its kind's effects, and for a publisher request the
    effect it recorded (``statements.effect``; ``crawl_blocked`` and ``blurb_off`` are flags or effects alike)."""
    for wanted in (w for w in (effect, flag) if w is not None):
        allowed = _EFFECTS.get(request.kind)
        if request.kind is LegalKind.PUBLISHER:
            allowed = frozenset({str(request.statements.get("effect", ""))})
        if allowed is not None and wanted not in allowed:
            raise LegalError(f"request {request.request_id}: a {request.kind} asks for "
                             f"{' or '.join(sorted(allowed)) or 'no recorded effect'}, not {wanted}")  # fmt: skip


async def record_citation(conn: AsyncConn, request_id: UUID, suppression_id: UUID) -> None:
    """Store a suppression the request led to in ``suppression_ids`` (§2.9: ``accepted`` → ``closed``)."""
    await conn.execute(
        "UPDATE legal_requests SET suppression_ids = array_append(suppression_ids, %s) WHERE request_id = %s",
        [suppression_id, request_id],
    )
