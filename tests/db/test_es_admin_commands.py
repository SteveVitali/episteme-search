"""Every ``es-admin`` command of §8.12's table, run through ``admin.main`` as ``es_api`` against a migrated clone (spec
Part 08 §8.12; Part 03 §3.2.3; Part 02 §2.9 "Audit"; REQ-C6-31; M4b.4 deliverable 10, ADR-070's per-command harness).

``CASES`` is the one table: one argv template per command (and per variant §8.12 names: ``outlet flag --request`` and
``--mirror-later``, ``backfill seed --file``), the state it needs, and the ``audit_log`` rows the command must write:
actor ``es-admin``, the action, the object, and the reason where §8.12 shows ``--reason``. A command that changes
nothing writes no row. ``ES_DATABASE_URL`` is ``es_api``'s DSN, so the role's grants are what each command runs with
(no command uses ``es_owner``, O2). A completeness test walks the parser: a new command without a row here fails.
The ``es-edge`` commands are REQ-F1-19's (M4c.4a).

Then the behaviour §8.12 gives the account and key commands: an ambiguous key prefix, the suspension fields, sessions
and monitors (Part 07 §7.4), the termination's ban, the sign-up switch, the vendor block, and the 403
``account-suspended`` on REST and on MCP (EP-18). Accounts, documents and requests are synthetic.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import anyio
import psycopg
import pytest

from es.config.secrets import test_value
from es.ids import IdPrefix, format_id
from es.ingest import rights
from es.ingest.rights import RIGHTS_COMPONENT
from es.ops import accounts, admin, content
from es.ops.policy import set_policy
from es.registry import loader
from es.registry.data import read_registry
from es.shell.accounts import identity_hash
from es.shell.keys import mint_key
from es.shell.legal import LegalKind, add_request
from es.shell.safety import install_store
from tests.db.jobs import connect
from tests.db.retention_rows import stored_file
from tests.db.rights_rows import store_document
from tests.support.database import Database
from tests.support.pipeline import run
from tests.support.registry import fixture_registry
from tests.support.safety import FlakyStore
from tests.support.search import scalar
from tests.support.shell import IP_KEY

type Conn = psycopg.Connection[Any]
type AsyncConn = psycopg.AsyncConnection[Any]
type Subs = dict[str, str]

ACTOR = "es-admin"
GAZETTE = "gazette.example"
WARC = "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260101000000-00001.warc.gz"
# name: (outlet, url_key)
DOCUMENTS = {"a": (GAZETTE, "gazette.example/politics/a"), "b": (GAZETTE, "gazette.example/b"),
             "t": ("tribune.test", "tribune.test/t")}  # fmt: skip


# ---- shared helpers (test_ai_output.py and test_audit_events.py use them too) ---------------------------------------


def es_admin(db: Database, monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    """``es-admin <argv>`` as the deployed command runs it, connected as ``es_api``; its log goes to this test's
    standard error."""
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
    monkeypatch.setattr(admin.log, "handlers", [])  # main installs its handler on the captured standard error
    return admin.main(list(argv))


def as_api[T](db: Database, step: Callable[[AsyncConn], Awaitable[T]]) -> T:
    """``step`` on an autocommit ``es_api`` connection."""

    async def body() -> T:
        async with await connect(db.dsn_as("es_api")) as aconn:
            return await step(aconn)

    result: T = run(body())
    return result


def last_audit_id(conn: Conn) -> int:
    return int(scalar(conn, "SELECT coalesce(max(audit_id), 0) FROM audit_log"))


def audits_since(conn: Conn, audit_id: int) -> list[tuple[Any, ...]]:
    """(actor, action, object_kind, object_id, old_value, new_value, at) of the rows after ``audit_id``."""
    return conn.execute(
        "SELECT actor, action, object_kind, object_id, old_value, new_value, at FROM audit_log WHERE audit_id > %s "
        "ORDER BY audit_id",
        [audit_id],
    ).fetchall()


def stored_documents(db: Database, conn: Conn) -> dict[str, UUID]:
    """The test registry loaded and the ``DOCUMENTS``, live, each with a ready summary and a WARC pointer."""
    as_api(db, lambda aconn: loader.load_registry(aconn, fixture_registry(), actor="test"))
    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    by_domain = fixture_registry().by_domain()
    file_id = stored_file(conn, 1, path=WARC)
    out: dict[str, UUID] = {}
    for i, (name, (domain, key)) in enumerate(DOCUMENTS.items()):
        record = rights.resolve(by_domain[domain].outlet_rights(1, loaded_at), [], rights_vid=vid)
        out[name] = store_document(conn, domain, record, name, url_key=key)
        conn.execute(
            "UPDATE documents SET origin_file_id = %s, origin_offset = %s, origin_length = 500 WHERE document_id = %s",
            [file_id, 1000 * (i + 1), out[name]],
        )
    return out


def doc_ref(document_id: UUID) -> str:
    return format_id(IdPrefix.DOCUMENT, document_id)


def legal_row(conn: Conn, kind: str, state: str = "accepted", **jsonb: Any) -> str:
    """A ``legal_requests`` row (the operator entered it earlier); ``jsonb`` sets ``verification`` or
    ``statements``."""
    row = conn.execute(
        "INSERT INTO legal_requests (request_id, kind, state, verification, statements) "
        "VALUES (uuidv7(), %s, %s, %s, %s) RETURNING request_id",
        [kind, state, json.dumps(jsonb.get("verification", {})), json.dumps(jsonb.get("statements", {}))],
    ).fetchone()
    assert row is not None
    return str(row[0])


def publisher_request(conn: Conn, domain: str = GAZETTE, dmarc: str = "pass", effect: str = "ai_off") -> str:
    """An accepted ``publisher_request`` for ``effect`` whose email passed DMARC for ``domain`` (§8.10); it may be
    cited only for that effect or flag (§2.9 "Effects available")."""
    verification = {"method": "dmarc", "domain": domain, "dmarc": dmarc, "checked_at": "2026-01-01T00:00:00Z"}
    return legal_row(conn, "publisher_request", verification=verification,
                     statements={"scope": "outlet", "effect": effect})  # fmt: skip


def new_account(db: Database, github_id: int, *, keys: int = 0) -> tuple[UUID, list[Any]]:
    """An account made by ``account create``'s function, with ``keys`` keys minted by the console's function."""

    async def step(aconn: AsyncConn) -> tuple[UUID, list[Any]]:
        account = await admin.account_create(aconn, github_id=github_id, login=f"fixture-{github_id}")
        return account, [await mint_key(aconn, account_id=account, name=f"k{n}", ip_key=IP_KEY) for n in range(keys)]

    return as_api(db, step)


# ---- the harness ---------------------------------------------------------------------------------------------------


@dataclass
class Env:
    db: Database
    conn: Conn
    monkeypatch: pytest.MonkeyPatch


type Setup = Callable[[Env], Subs]
type Check = Callable[[Env, Subs, str], None]


def _account(env: Env) -> Subs:
    account, [key] = new_account(env.db, 4101, keys=1)
    return {"acc": format_id(IdPrefix.ACCOUNT, account), "login": "fixture-4101",
            "key": format_id(IdPrefix.KEY, key.key_id), "prefix": key.display_prefix}  # fmt: skip


def _suspended(env: Env) -> Subs:
    subs = _account(env)
    as_api(env.db, lambda aconn: accounts.account_suspend(aconn, subs["acc"], reason="earlier review"))
    return subs


def _documents(env: Env) -> Subs:
    docs = stored_documents(env.db, env.conn)
    return {"doc": doc_ref(docs["a"]), "domain": GAZETTE, "url": "https://" + DOCUMENTS["a"][1]}


def _suppressed(env: Env) -> Subs:
    subs = _documents(env)

    async def step(aconn: AsyncConn) -> str:
        scope = content.parse_scope(document=subs["doc"])
        return str((await content.suppression_apply(aconn, scope, "ai_off", "policy", reason="earlier")).suppression_id)

    return subs | {"sid": as_api(env.db, step)}


def _with_request(env: Env) -> Subs:
    return _documents(env) | {"req": publisher_request(env.conn, effect="blurb_off")}  # the flag the row sets


def _path(at: datetime) -> str:
    return f"crawl-data/CC-NEWS/{at:%Y/%m}/CC-NEWS-{at:%Y%m%d%H%M%S}-00001.warc.gz"


def _registry(env: Env) -> Subs:
    """The test registry loaded: the backfill commands refuse while no version is stored (Part 02 §2.4; Q-110)."""
    as_api(env.db, lambda aconn: loader.load_registry(aconn, fixture_registry(), actor="test"))
    return {}


def _committed_v1(env: Env) -> Subs:
    """The image's committed version 1 loaded by the command's function, as ``registry load 1`` stores it."""
    as_api(env.db, lambda aconn: admin.registry_load(aconn, 1, reason="first load"))
    return {}


def _read_file(env: Env) -> Subs:
    """A file a day old read to ``done`` and its job ``succeeded``, with no stored document: a reset selects it."""
    _registry(env)
    path = _path(scalar(env.conn, "SELECT now()").astimezone(UTC).replace(microsecond=0) - timedelta(days=1))
    file_id = scalar(env.conn, "INSERT INTO ingest_files (adapter_id, path, state, started_at, finished_at, counters) "
                     "VALUES (1, %s, 'done', now(), now(), '{\"captures\": 4, \"unlisted\": 4}') RETURNING file_id",
                     [path])  # fmt: skip
    env.conn.execute("INSERT INTO jobs (kind, natural_key, state, payload, finished_at) VALUES ('ingest_file', %s, "
                     "'succeeded', jsonb_build_object('file_id', %s::int, 'path', %s::text), now())",
                     [path, file_id, path])  # fmt: skip
    return {"path": path}


def _listing(env: Env) -> Subs:
    """The CC-NEWS listing the real client would read: one file a day old (the client itself is refused in tests)."""
    _registry(env)
    path = _path(scalar(env.conn, "SELECT now()").astimezone(UTC).replace(microsecond=0) - timedelta(days=1))
    env.monkeypatch.setattr(admin, "production_client", lambda: SimpleNamespace(close=lambda: None))
    env.monkeypatch.setattr(admin, "fetch_listings", lambda _client, _months, _v: [SimpleNamespace(paths=[path])])
    return {"path": path}


def _file(state: str, *, registry: bool = False) -> Setup:
    def setup(env: Env) -> Subs:
        if registry:
            _registry(env)
        path = _path(datetime(2026, 1, 2, tzinfo=UTC))
        env.conn.execute("INSERT INTO ingest_files (adapter_id, path, state) VALUES (1, %s, %s)", [path, state])
        return {"path": path}

    return setup


def _job(env: Env) -> Subs:
    job = scalar(env.conn, "INSERT INTO jobs (kind, natural_key) VALUES ('embed', 'embed:x:0') RETURNING job_id")
    return {"job": str(job)}


def _vendor_block(env: Env) -> Subs:
    env.conn.execute("INSERT INTO instance_state (key, value, updated_at) VALUES ('llm_vendor_block', "
                     "to_jsonb(now()), now())")  # fmt: skip
    return {}


def _policy(key: str, value: Any) -> Setup:
    def setup(env: Env) -> Subs:
        stored = env.conn.execute("SELECT value FROM policy_config WHERE key = %s", [key]).fetchone()
        if stored is None or stored[0] != value or type(stored[0]) is not type(value):
            as_api(env.db, lambda aconn: set_policy(aconn, key, value, actor="test", reason="harness state"))
        return {}

    return setup


def _today(env: Env) -> Subs:
    return {"today": scalar(env.conn, "SELECT (now() AT TIME ZONE 'UTC')::date").isoformat()}


def _received(env: Env) -> Subs:
    return {"req": legal_row(env.conn, "other", "received")}


def _reply_due(env: Env) -> Subs:
    """A DMCA notice lacking (i) only: the one reply is due (Q-92)."""
    elements = {e: e != "i" for e in ("i", "ii", "iii", "iv", "v", "vi")}

    async def step(aconn: AsyncConn) -> str:
        added = await add_request(aconn, LegalKind.DMCA, actor="test", target_urls=["https://gazette.example/x"],
                                  statements={"elements": elements})  # fmt: skip
        return str(added.request_id)

    return {"req": as_api(env.db, step)}


def _webhook_monitor(env: Env) -> Subs:
    from tests.support.monitors import insert_monitor

    account, _ = new_account(env.db, 4102)
    insert_monitor(env.conn, uuid4(), account)
    return {}


# Checks of each command's effect, read as the owner.


def _status(expected: str) -> Check:
    def check(env: Env, subs: Subs, _out: str) -> None:
        found = scalar(env.conn, "SELECT status::text FROM accounts WHERE github_user_id = 4101")
        assert found == expected

    return check


def _gone(env: Env, _subs: Subs, _out: str) -> None:
    assert scalar(env.conn, "SELECT count(*) FROM accounts WHERE github_user_id = 4101") == 0
    assert scalar(env.conn, "SELECT reason FROM banned_identities") == "abuse"


def _printed(*parts: str) -> Check:
    def check(_env: Env, subs: Subs, out: str) -> None:
        for part in parts:
            assert part.format(**subs) in out, (part, out)

    return check


def _formatted(value: Any, subs: Subs) -> Any:
    if isinstance(value, str):
        return value.format(**subs)
    if isinstance(value, list | tuple):
        return type(value)(_formatted(v, subs) for v in value)
    return value


def _sql(sql: str, expected: Any) -> Check:
    def check(env: Env, subs: Subs, _out: str) -> None:
        assert env.conn.execute(sql.format(**subs)).fetchall() == _formatted(expected, subs)

    return check


@dataclass(frozen=True)
class Case:
    """One command: ``argv`` (``str.format`` templates over the setup's values); the ``audit_log`` rows it writes as
    (action, object_kind, object_id pattern, reason or None where §8.12 shows none); its effect."""

    argv: tuple[str, ...]
    audits: tuple[tuple[str, str, str, str | None], ...] = ()
    setup: Setup | None = None
    check: Check | None = None
    variant: str = ""

    @property
    def command(self) -> tuple[str, str]:
        return self.argv[0], self.argv[1]

    @property
    def id(self) -> str:
        return " ".join(self.command) + (f" {self.variant}" if self.variant else "")


R = "harness reason"
# The image's committed version 1 (Part 02 §2.4): a first load writes one `outlet.rights` row per outlet, in the file's
# order, and one `registry.load` row; the reason is the version's note (the loader's audit rows carry no `reason`).
V1 = read_registry(1)
V1_AUDITS = (*(("outlet.rights", "outlet", r.domain, None) for r in V1.rows),
             ("registry.load", "registry_version", "1", None))  # fmt: skip
CASES: tuple[Case, ...] = (
    Case(("account", "show", "{login}"), setup=_account,
         check=_printed("account {acc} login fixture-4101 status active", "{prefix} active 'k0'")),
    Case(("account", "create", "--github-id", "4201", "--login", "fixture-new"),
         (("account_create", "account", "acc_*", None),),
         check=_sql("SELECT github_login, tos_version FROM accounts", [("fixture-new", "pre-launch")])),
    Case(("account", "suspend", "{acc}", "--reason", R), (("account.suspend", "account", "{acc}", R),),
         setup=_account, check=_status("suspended")),
    Case(("account", "unsuspend", "{acc}", "--reason", R), (("account.unsuspend", "account", "{acc}", R),),
         setup=_suspended, check=_status("active")),
    Case(("account", "plan", "{acc}", "bench", "--reason", R), (("account.plan", "account", "{acc}", R),),
         setup=_account, check=_sql("SELECT plan FROM accounts WHERE github_user_id = 4101", [("bench",)])),
    Case(("account", "terminate", "{acc}", "--reason", R),
         (("key_revoke", "api_key", "{key}", "account_deleted"), ("account.terminate", "account", "{acc}", R)),
         setup=_account, check=_gone),
    Case(("key", "create", "--account", "{login}", "--name", "second"), (("key_create", "api_key", "key_*", None),),
         setup=_account, check=_sql("SELECT count(*) FROM api_keys WHERE status = 'active'", [(2,)])),
    Case(("key", "revoke", "{key}"), (("key_revoke", "api_key", "{key}", "operator"),), setup=_account,
         check=_sql("SELECT status::text, revoked_reason FROM api_keys", [("revoked", "operator")])),
    Case(("signup", "pause", "--reason", R), (("policy.set", "policy_config", "signup_open", R),),
         setup=_policy("signup_open", True),
         check=_sql("SELECT value FROM policy_config WHERE key = 'signup_open'", [(False,)])),
    Case(("signup", "resume", "--reason", R), (("policy.set", "policy_config", "signup_open", R),),
         setup=_policy("signup_open", False),
         check=_sql("SELECT value FROM policy_config WHERE key = 'signup_open'", [(True,)])),
    Case(("policy", "set", "blurb_cap_chars", "120", "--reason", R),
         (("policy.set", "policy_config", "blurb_cap_chars", R),),
         check=_sql("SELECT value FROM policy_config WHERE key = 'blurb_cap_chars'", [(120,)])),
    Case(("policy", "show"), check=_printed("blurb_cap_chars = ", "window_days = ")),
    Case(("ai-output", "purge", "{doc}", "--reason", R), (("ai_output.purge", "document", "{doc}", R),),
         setup=_documents, check=_sql("SELECT count(*) FROM summaries", [(2,)])),
    Case(("suppression", "apply", "--document", "{doc}", "--effect", "ai_off", "--basis", "policy", "--reason", R),
         (("suppression.apply", "suppression", "*-*-*-*-*", R),), setup=_documents,
         check=_sql("SELECT scope::text, effect::text, basis::text, actor FROM suppressions",
                    [("document", "ai_off", "policy", ACTOR)])),
    Case(("suppression", "lift", "{sid}", "--reason", R), (("suppression.lift", "suppression", "*-*-*-*-*", R),),
         setup=_suppressed,
         check=_sql("SELECT lifts::text[] FROM suppressions WHERE is_lift", [(["{sid}"],)])),
    Case(("outlet", "flag", "{domain}", "summary_disabled", "on", "--reason", R),
         (("outlet.rights", "outlet", GAZETTE, R),), setup=_documents,
         check=_sql("SELECT summary_disabled FROM outlets WHERE domain = '{domain}'", [(True,)])),
    Case(("outlet", "flag", "{domain}", "blurb_off", "on", "--reason", R, "--request", "{req}"),
         (("outlet.rights", "outlet", GAZETTE, R),), setup=_with_request, variant="--request",
         check=_sql("SELECT new_value->>'request_ref' FROM audit_log WHERE action = 'outlet.rights' "
                    "AND actor = 'es-admin'", [("{req}",)])),
    Case(("outlet", "flag", "{domain}", "crawl_blocked", "on", "--reason", R, "--mirror-later"),
         (("outlet.rights", "outlet", GAZETTE, R),), setup=_documents, variant="--mirror-later",
         check=_sql("SELECT new_value->'mirror_later' FROM audit_log WHERE action = 'outlet.rights' "
                    "AND actor = 'es-admin'", [(True,)])),
    Case(("backfill", "seed", "--reason", R), (("backfill_seed", "ingest_files", "backfill", R),), setup=_listing,
         check=_sql("SELECT path, state::text FROM ingest_files", [("{path}", "listed")])),
    Case(("backfill", "seed", "--file", "{path}", "--reason", R), (("backfill_file", "ingest_file", "{path}", R),),
         setup=_file("failed", registry=True), variant="--file",
         check=_sql("SELECT state::text FROM ingest_files", [("listed",)])),
    Case(("backfill", "reset", "--reason", R), (("backfill_reset", "ingest_file", "{path}", R),), setup=_read_file,
         check=_sql("SELECT f.state::text, f.counters, j.state::text, j.generation FROM ingest_files f JOIN jobs j "
                    "ON j.natural_key = f.path", [("listed", {}, "queued", 1)])),
    Case(("backfill", "reset", "--dry-run"), setup=_read_file, variant="--dry-run",
         check=_printed("{path}  done  no stored document (succeeded)  requeue",
                        "reset 1 files (before the registry 0, no stored document 1, listed without a live job 0)")),
    Case(("registry", "load", "1", "--reason", R), V1_AUDITS,
         check=_sql("SELECT registry_version, row_count, note FROM outlet_registry_versions",
                    [(1, len(V1.rows), R)])),
    Case(("registry", "show"), setup=_committed_v1,
         check=_printed(f"stored: version 1  sha256 {V1.sha256.hex()[:12]}  {len(V1.rows)} rows",
                        "note: first load", f"image: version 1  sha256 {V1.sha256.hex()[:12]}  stored",
                        "image: version 2", "  not stored")),
    Case(("ingest-file", "skip", "{path}", "--reason", R), (("ingest_file_skip", "ingest_file", "{path}", R),),
         setup=_file("listed"), check=_sql("SELECT state::text, state_reason FROM ingest_files",
                                           [("skipped", "operator")])),
    Case(("job", "cancel", "{job}", "--reason", R), (("job_cancel", "job", "{job}", R),), setup=_job,
         check=_sql("SELECT state::text FROM jobs WHERE job_id = {job}", [("cancelled",)])),
    Case(("llm", "clear-vendor-block", "--reason", R),
         (("llm.clear_vendor_block", "instance_state", "llm_vendor_block", R),), setup=_vendor_block,
         check=_sql("SELECT count(*) FROM instance_state WHERE key = 'llm_vendor_block'", [(0,)])),
    Case(("banner", "set", "Maintenance at 02:00 UTC"), (("policy.set", "policy_config", "console_banner",
                                                          "banner set"),),
         check=_sql("SELECT value->>'message' FROM policy_config WHERE key = 'console_banner'",
                    [("Maintenance at 02:00 UTC",)])),
    Case(("banner", "clear"), (("policy.set", "policy_config", "console_banner", "banner clear"),),
         setup=_policy("console_banner", {"message": "An earlier notice"}),
         check=_sql("SELECT value FROM policy_config WHERE key = 'console_banner'", [(None,)])),
    Case(("terms", "publish", "terms", "2026-12-22", "--effective", "{today}"),
         (("policy.set", "policy_config", "terms_version", "terms publish terms 2026-12-22 --effective {today} "
           "(material)"),), setup=_today,
         check=_sql("SELECT value->>'current' FROM policy_config WHERE key = 'terms_version'", [("2026-12-22",)])),
    Case(("legal", "list"), setup=_received, check=_printed("{req}  other  received")),
    Case(("legal", "show", "{req}"), setup=_received, check=_printed("request {req}  other  received")),
    Case(("legal", "add", "--kind", "dmca_notice", "--url", "https://gazette.example/politics/a",
          *(x for e in ("i", "ii", "iii", "iv", "v", "vi") for x in ("--element", e)), "--name", "Fixture Rights",
          "--email", "rights@example.org"),
         (("legal.decide", "legal_request", "*-*-*-*-*", None),),
         check=_sql("SELECT kind::text, state::text FROM legal_requests", [("dmca_notice", "received")])),
    Case(("legal", "state", "{req}", "accepted", "--reason", R), (("legal.decide", "legal_request", "{req}", R),),
         setup=_received, check=_sql("SELECT state::text FROM legal_requests", [("accepted",)])),
    Case(("legal", "replied", "{req}"), (("legal.replied", "legal_request", "{req}", None),), setup=_reply_due,
         check=_sql("SELECT statements ? 'reply_sent_at' FROM legal_requests", [(True,)])),
    Case(("window", "set", "45", "--reason", R), (("policy.set", "policy_config", "window_days", R),),
         check=_sql("SELECT value FROM policy_config WHERE key = 'window_days'", [(45,)])),
    Case(("webhook", "master-replaced", "--reason", R), (("webhook_master_replaced", "monitors", "webhook", R),),
         setup=_webhook_monitor,
         check=_sql("SELECT status::text, status_reason FROM monitors", [("suspended", "secret_reset_required")])),
)  # fmt: skip

# §8.12's table, the es-edge row excepted (REQ-F1-19): every command it names exists in the parser.
SECTION_8_12 = {
    ("account", "show"), ("account", "create"), ("account", "suspend"), ("account", "unsuspend"),
    ("account", "plan"), ("account", "terminate"), ("key", "create"), ("key", "revoke"), ("signup", "pause"),
    ("signup", "resume"),
    ("policy", "set"), ("policy", "show"), ("ai-output", "purge"), ("suppression", "apply"), ("suppression", "lift"),
    ("outlet", "flag"), ("backfill", "seed"), ("backfill", "reset"), ("registry", "load"), ("registry", "show"),
    ("ingest-file", "skip"), ("job", "cancel"), ("llm", "clear-vendor-block"),
    ("banner", "set"), ("banner", "clear"), ("terms", "publish"), ("legal", "list"), ("legal", "show"),
    ("legal", "add"), ("legal", "state"), ("legal", "replied"),
}  # fmt: skip


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_each_command_runs_as_es_api_and_writes_exactly_its_audit_rows(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], case: Case
) -> None:
    """REQ-C6-31: each command of §8.12 exits 0 with ``es_api``'s grants; each change writes its ``audit_log`` rows in
    its transaction (actor ``es-admin``, ``new_value`` carrying the reason, Part 02 §2.9); a read writes none."""
    env = Env(db, conn, monkeypatch)
    subs = case.setup(env) if case.setup else {}
    before = last_audit_id(conn)
    capfd.readouterr()
    code = es_admin(db, monkeypatch, *(a.format(**subs) for a in case.argv))
    out, err = capfd.readouterr()
    assert code == 0, err
    rows = audits_since(conn, before)
    assert [r[1] for r in rows] == [a[0] for a in case.audits], rows
    for (actor, action, kind, object_id, _old, new, _at), (_, want_kind, want_id, reason) in zip(
        rows, case.audits, strict=True
    ):
        assert (actor, kind) == (ACTOR, want_kind), action
        assert fnmatchcase(object_id, want_id.format(**subs)), (action, object_id)
        if reason is not None:
            assert new["reason"] == reason.format(**subs), (action, new)
    if case.check is not None:
        case.check(env, subs, out)


def _parser_commands() -> set[tuple[str, str]]:
    def subcommands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
        [action] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        return dict(action.choices)

    return {(group, command) for group, sub in subcommands(admin._parser()).items() for command in subcommands(sub)}


def test_the_harness_covers_every_command_the_parser_exposes_and_every_command_of_section_8_12() -> None:
    """REQ-C6-31's "a test per es-admin command": a command added to the parser without a ``CASES`` row fails here,
    as does a §8.12 command missing from the parser."""
    exposed = _parser_commands()
    assert {c.command for c in CASES} == exposed
    assert exposed >= SECTION_8_12, SECTION_8_12 - exposed
    assert len({c.id for c in CASES}) == len(CASES)


def test_es_api_is_neither_a_superuser_nor_the_owner_of_what_the_commands_write(conn: Conn) -> None:
    """The harness's premise (§8.12, O2): ``es_api``'s grants, not ownership, decide what each command may do."""
    assert conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'es_api'").fetchall() == [
        (False, False)
    ]
    owners = conn.execute(
        "SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public' AND tablename IN ('audit_log', "
        "'accounts', 'api_keys', 'suppressions', 'summaries', 'policy_config', 'legal_requests', 'outlets')"
    ).fetchall()
    assert ("es_api",) not in owners and owners


# ---- key revoke: a prefix names one key -----------------------------------------------------------------------------


def test_key_revoke_refuses_an_ambiguous_prefix_listing_the_matches_and_revokes_by_key_id_or_a_unique_prefix(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """§8.12: ``key revoke`` refuses an ambiguous prefix and lists the matches; nothing is revoked or audited."""
    _, keys = new_account(db, 4301, keys=3)
    for n, key in enumerate(keys):
        conn.execute("UPDATE api_keys SET display_prefix = %s WHERE key_id = %s", [f"esk_Zq7{n}aaaa", key.key_id])
    refs = [format_id(IdPrefix.KEY, k.key_id) for k in keys]
    before = last_audit_id(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "key", "revoke", "esk_Zq7") == 1
    err = capfd.readouterr().err
    assert "names 3 live keys" in err
    for n, ref in enumerate(refs):
        assert f"esk_Zq7{n}aaaa {ref} active" in err
    assert scalar(conn, "SELECT count(*) FROM api_keys WHERE status = 'active'") == 3
    assert audits_since(conn, before) == []

    assert es_admin(db, monkeypatch, "key", "revoke", refs[0]) == 0  # by key_ id
    assert es_admin(db, monkeypatch, "key", "revoke", "esk_Zq71") == 0  # a prefix naming one live key
    assert es_admin(db, monkeypatch, "key", "revoke", "esk_Zq7") == 0  # only one live key is left under it
    statuses = conn.execute("SELECT key_id, status::text, revoked_reason FROM api_keys").fetchall()
    assert {(s, r) for _, s, r in statuses} == {("revoked", "operator")}
    rows = audits_since(conn, before)
    assert [(r[0], r[1], r[3], r[5]["reason"]) for r in rows] == [
        (ACTOR, "key_revoke", ref, "operator") for ref in refs
    ]
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "key", "revoke", refs[0]) == 1  # no longer live
    assert "not a live key" in capfd.readouterr().err


# ---- account suspend, unsuspend, terminate ---------------------------------------------------------------------------


def _monitors(conn: Conn, account: UUID) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT status::text, status_reason FROM monitors WHERE account_id = %s ORDER BY monitor_id", [account]
    ).fetchall()


def test_account_suspend_sets_the_fields_ends_the_sessions_holds_the_monitors_and_unsuspend_releases_them(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """§8.12 ``account suspend --reason``: ``status``, ``suspended_at``, ``suspended_reason``; every session deleted
    (§8.2); active monitors ``account_suspended`` and a failing one kept (Part 07 §7.4); ``account.suspend`` audited.
    ``unsuspend`` clears the fields and releases the monitors; another account is untouched."""
    from tests.support.console import new_session
    from tests.support.monitors import insert_monitor

    account, _ = new_account(db, 4401)
    other, _ = new_account(db, 4402)
    for who in (account, account, other):
        new_session(db, who)
    first = sorted([uuid4(), uuid4()])
    insert_monitor(conn, first[0], account)
    insert_monitor(conn, first[1], account, status="suspended", reason="webhook_failing")
    insert_monitor(conn, uuid4(), other)
    ref = format_id(IdPrefix.ACCOUNT, account)
    before = last_audit_id(conn)

    capfd.readouterr()
    assert es_admin(db, monkeypatch, "account", "suspend", "fixture-4401", "--reason", "scraping beyond the AUP") == 0
    assert "2 sessions ended" in capfd.readouterr().err
    row = conn.execute("SELECT status::text, suspended_at IS NOT NULL, suspended_reason FROM accounts "
                       "WHERE account_id = %s", [account]).fetchone()  # fmt: skip
    assert row == ("suspended", True, "scraping beyond the AUP")
    assert scalar(conn, "SELECT count(*) FROM console_sessions WHERE account_id = %s", [account]) == 0
    assert scalar(conn, "SELECT count(*) FROM console_sessions WHERE account_id = %s", [other]) == 1
    assert _monitors(conn, account) == [("suspended", "account_suspended"), ("suspended", "webhook_failing")]
    assert _monitors(conn, other) == [("active", None)]
    [audit] = audits_since(conn, before)
    assert audit[:5] == (ACTOR, "account.suspend", "account", ref, {"status": "active"})
    assert audit[5]["status"] == "suspended" and audit[5]["reason"] == "scraping beyond the AUP"
    assert audit[5]["sessions_ended"] == 2

    assert es_admin(db, monkeypatch, "account", "suspend", ref, "--reason", "again") == 1  # not active
    middle = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "account", "unsuspend", ref, "--reason", "appeal upheld") == 0
    row = conn.execute("SELECT status::text, suspended_at, suspended_reason FROM accounts WHERE account_id = %s",
                       [account]).fetchone()  # fmt: skip
    assert row == ("active", None, None)
    assert _monitors(conn, account) == [("active", None), ("suspended", "webhook_failing")]
    [audit] = audits_since(conn, middle)
    assert audit[:5] == (ACTOR, "account.unsuspend", "account", ref, {"status": "suspended"})
    assert audit[5] == {"status": "active", "reason": "appeal upheld"}
    assert es_admin(db, monkeypatch, "account", "unsuspend", ref, "--reason", "again") == 1  # not suspended


# ---- account plan (§8.12 as Q-111 amends it; M4c.10c deliverable 4; ADR-089) -----------------------------------------


def _plan(conn: Conn, account: UUID) -> str:
    return str(scalar(conn, "SELECT plan FROM accounts WHERE account_id = %s", [account]))


def _written(conn: Conn) -> tuple[Any, ...]:
    """What a refused or no-op command must leave as it was: every account's plan and the audit log's length."""
    return (conn.execute("SELECT account_id, plan FROM accounts ORDER BY account_id").fetchall(), last_audit_id(conn))


def test_account_plan_moves_an_account_to_bench_and_back_to_free_with_one_audit_row_each(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """§10.13's benchmark: ``bench``, then ``free`` again, by ``acc_`` id and by login; each change one
    ``account.plan`` row (actor ``es-admin``, ``old``/``new`` plan and the reason, no login or GitHub id)."""
    account, _ = new_account(db, 4701)
    other, _ = new_account(db, 4702)
    ref = format_id(IdPrefix.ACCOUNT, account)
    before = last_audit_id(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "account", "plan", ref, "bench", "--reason", "the section 10.13 benchmark") == 0
    assert f"{ref}: plan free → bench" in capfd.readouterr().err
    assert (_plan(conn, account), _plan(conn, other)) == ("bench", "free")
    assert es_admin(db, monkeypatch, "account", "plan", "Fixture-4701", "free", "--reason", "benchmark done") == 0
    assert f"{ref}: plan bench → free" in capfd.readouterr().err
    assert _plan(conn, account) == "free"
    rows = audits_since(conn, before)
    assert [r[:6] for r in rows] == [
        (ACTOR, "account.plan", "account", ref, {"plan": "free"},
         {"plan": "bench", "reason": "the section 10.13 benchmark"}),
        (ACTOR, "account.plan", "account", ref, {"plan": "bench"}, {"plan": "free", "reason": "benchmark done"}),
    ]  # fmt: skip
    assert "fixture-4701" not in json.dumps([r[4:6] for r in rows]) and "4701" not in json.dumps([r[4:6] for r in rows])


def test_account_plan_refuses_an_unknown_plan_and_an_ambiguous_login_writing_nothing(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    account, _ = new_account(db, 4711)
    for github_id in (4712, 4713):  # one login, two accounts (a GitHub rename): the login names neither

        async def twice(aconn: AsyncConn, g: int = github_id) -> UUID:
            return await admin.account_create(aconn, github_id=g, login="fixture-twice")

        as_api(db, twice)
    before = _written(conn)
    capfd.readouterr()
    ref = format_id(IdPrefix.ACCOUNT, account)
    assert es_admin(db, monkeypatch, "account", "plan", ref, "enterprise", "--reason", "no such plan") == 1
    assert "no plan 'enterprise' in quotas.toml (plans: bench, free)" in capfd.readouterr().err
    assert es_admin(db, monkeypatch, "account", "plan", "fixture-twice", "bench", "--reason", "which one") == 1
    assert "'fixture-twice' names 2 accounts; give its acc_ id" in capfd.readouterr().err
    assert es_admin(db, monkeypatch, "account", "plan", ref, "bench", "--reason", "") == 1  # _reason's rule
    assert _written(conn) == before


def test_account_plan_to_the_plan_it_has_writes_nothing_and_exits_0(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    account, _ = new_account(db, 4721)
    ref = format_id(IdPrefix.ACCOUNT, account)
    before = _written(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "account", "plan", ref, "free", "--reason", "already there") == 0
    assert f"{ref} is already on plan free" in capfd.readouterr().err
    assert _written(conn) == before


def test_account_plan_needs_a_reason() -> None:
    with pytest.raises(SystemExit) as refused:
        admin._parser().parse_args(["account", "plan", "acc_x", "bench"])
    assert refused.value.code == 2
    parsed = admin._parser().parse_args(["account", "plan", "fixture-1", "bench", "--reason", "r"])
    assert (parsed.group, parsed.command, parsed.account, parsed.plan, parsed.reason) == (
        "account", "plan", "fixture-1", "bench", "r",
    )  # fmt: skip


def test_a_suspended_account_can_be_moved_and_stays_suspended(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plan is not a status: moving a suspended account changes its plan only."""
    account, _ = new_account(db, 4731)
    ref = format_id(IdPrefix.ACCOUNT, account)
    as_api(db, lambda aconn: accounts.account_suspend(aconn, ref, reason="earlier review"))
    assert es_admin(db, monkeypatch, "account", "plan", ref, "bench", "--reason", "benchmark") == 0
    row = conn.execute("SELECT plan, status::text, suspended_reason FROM accounts WHERE account_id = %s",
                       [account]).fetchone()  # fmt: skip
    assert row == ("bench", "suspended", "earlier review")


def test_account_plan_refuses_when_the_plan_changed_after_it_was_read(db: Database, conn: Conn) -> None:
    """The update is guarded on the plan it read: a change between the read and the update matches no row, and the
    command writes nothing (its transaction rolls back)."""
    account, _ = new_account(db, 4741)
    ref = format_id(IdPrefix.ACCOUNT, account)
    before = last_audit_id(conn)

    async def step(aconn: AsyncConn) -> None:
        real = aconn.execute

        async def execute(query: Any, params: Any = None, **kw: Any) -> Any:
            if str(query).startswith("UPDATE accounts SET plan"):  # another session moved it first
                async with await connect(db.dsn_as("es_api")) as other:
                    await other.execute("UPDATE accounts SET plan = 'bench' WHERE account_id = %s", [account])
            return await real(query, params, **kw)

        aconn.execute = execute  # type: ignore[method-assign]
        await accounts.account_plan(aconn, ref, "bench", reason="the benchmark")

    with pytest.raises(accounts.AccountCommandError, match="its plan changed from free while this ran"):
        as_api(db, step)
    assert last_audit_id(conn) == before and _plan(conn, account) == "bench"  # the other session's, alone


def test_the_next_request_reads_the_new_plan_and_today_s_counters_carry_over(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§8.3's lookup reads ``a.plan`` on every request and nothing caches it, so EP-15's next answer has the new
    plan's limits, with no restart of the app; today's ``quota_counters`` and the ``api_rate`` state are not reset."""
    from tests.db.test_metering import metered_app
    from tests.support.mcp import mcp_http
    from tests.support.shell import make_keys

    account, [key] = make_keys(db, 4751)
    conn.execute("INSERT INTO quota_counters (window_start, account_id, quota, used) "
                 "VALUES (date_trunc('day', now(), 'UTC'), %s, 'search_daily', 12)", [account])  # fmt: skip
    app, _ = metered_app(db)  # one app for both requests: no restart between them

    async def usage() -> dict[str, Any]:
        async with mcp_http(app, key) as http:
            response = await http.get("/v1/usage")
        assert response.status_code == 200, response.text
        return dict(response.json()["data"])

    def search_daily(data: dict[str, Any]) -> tuple[int, int]:
        (row,) = [q for q in data["quotas"] if q["quota"] == "search_daily"]
        return row["limit"], row["used"]

    first = anyio.run(usage)
    assert first["plan"] == "free" and search_daily(first) == (500, 12)
    rates = conn.execute("SELECT subject, limit_class::text, tat FROM rate_limits ORDER BY 1, 2").fetchall()
    assert rates  # EP-15 charged rate_minute
    assert es_admin(db, monkeypatch, "account", "plan", format_id(IdPrefix.ACCOUNT, account), "bench", "--reason",
                    "the benchmark") == 0  # fmt: skip
    assert conn.execute("SELECT subject, limit_class::text, tat FROM rate_limits ORDER BY 1, 2").fetchall() == rates
    second = anyio.run(usage)
    assert second["plan"] == "bench" and search_daily(second) == (20000, 12)  # bench's limit, the day's usage kept


def test_account_terminate_revokes_the_keys_deletes_the_account_and_bans_its_identity_for_12_months_as_abuse(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§8.12 ``account terminate --reason``: keys revoked (``account_deleted``), the account deleted (§8.11), and the
    GitHub identity banned as ``abuse`` for 12 months (Part 02 §2.12) under the identity key's HMAC."""
    account, keys = new_account(db, 4501, keys=2)
    ref = format_id(IdPrefix.ACCOUNT, account)
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "account", "terminate", ref, "--reason", "repeat infringer") == 0
    assert scalar(conn, "SELECT count(*) FROM accounts WHERE account_id = %s", [account]) == 0
    assert scalar(conn, "SELECT count(*) FROM api_keys WHERE account_id = %s", [account]) == 0
    expected_hash = identity_hash(test_value("es-app-keys.identity_key"), 4501)
    ban = conn.execute("SELECT github_id_hash, reason, expires_at - now() FROM banned_identities").fetchall()
    assert [(bytes(h), r) for h, r, _ in ban] == [(expected_hash, "abuse")]
    assert timedelta(days=364) < ban[0][2] < timedelta(days=367)
    rows = audits_since(conn, before)
    assert sorted((r[1], r[3]) for r in rows[:-1]) == sorted(
        ("key_revoke", format_id(IdPrefix.KEY, k.key_id)) for k in keys
    )
    assert {r[5]["reason"] for r in rows[:-1]} == {"account_deleted"}
    assert rows[-1][:4] == (ACTOR, "account.terminate", "account", ref)
    assert rows[-1][5]["reason"] == "repeat infringer" and rows[-1][5]["ban"] == "abuse"
    assert rows[-1][5]["keys_revoked"] == 2
    assert "4501" not in str([r[4:6] for r in rows])  # the GitHub id never enters the audit trail
    assert es_admin(db, monkeypatch, "account", "terminate", ref, "--reason", "again") == 1


# ---- signup, the vendor block ----------------------------------------------------------------------------------------


def test_signup_pause_twice_is_refused_the_second_time(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """§8.12 ``signup pause`` / ``resume`` set ``signup_open`` through the audited write; a repeat is refused."""
    as_api(db, lambda aconn: set_policy(aconn, "signup_open", True, actor="test", reason="open"))
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "signup", "pause") == 0
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "signup", "pause") == 1
    assert "already paused" in capfd.readouterr().err
    assert scalar(conn, "SELECT value FROM policy_config WHERE key = 'signup_open'") is False
    [audit] = audits_since(conn, before)
    assert audit[1:4] == ("policy.set", "policy_config", "signup_open")
    assert audit[5]["reason"] == "signup pause"  # the default reason when none is given
    assert es_admin(db, monkeypatch, "signup", "resume") == 0
    assert es_admin(db, monkeypatch, "signup", "resume") == 1
    assert scalar(conn, "SELECT value FROM policy_config WHERE key = 'signup_open'") is True


def test_llm_clear_vendor_block_is_refused_when_unset_and_clears_one_that_is_set(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """Part 06 §6.10: the operator's clear of ``instance_state.llm_vendor_block``."""
    before = last_audit_id(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "llm", "clear-vendor-block") == 1
    assert "no vendor block is set" in capfd.readouterr().err
    assert audits_since(conn, before) == []
    set_at = scalar(conn, "INSERT INTO instance_state (key, value, updated_at) VALUES ('llm_vendor_block', "
                          "to_jsonb(now()), now()) RETURNING value")  # fmt: skip
    assert es_admin(db, monkeypatch, "llm", "clear-vendor-block", "--reason", "vendor confirmed") == 0
    assert scalar(conn, "SELECT count(*) FROM instance_state WHERE key = 'llm_vendor_block'") == 0
    [audit] = audits_since(conn, before)
    assert audit[1:6] == ("llm.clear_vendor_block", "instance_state", "llm_vendor_block", {"set_at": set_at},
                          {"reason": "vendor confirmed"})  # fmt: skip


# ---- suspension on both surfaces -------------------------------------------------------------------------------------


def test_a_suspended_account_gets_403_account_suspended_on_rest_and_on_mcp(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-C6-31's suspension test: after ``account suspend``, the account's key gets 403 ``account-suspended`` from
    the REST API and from MCP (EP-18), admission step 6; before it, both answer."""
    from tests.db.test_metering import metered_app
    from tests.support.mcp import envelope, mcp_http, probe
    from tests.support.shell import make_keys

    account, [key] = make_keys(db, 4601)
    app, _ = metered_app(db)

    async def calls() -> tuple[Any, Any]:
        async with mcp_http(app, key) as http:
            return await http.get("/v1/usage"), await probe(http, envelope("tools/list"))

    rest, mcp = anyio.run(calls)
    assert (rest.status_code, mcp.status_code) == (200, 200), (rest.text, mcp.text)
    assert es_admin(db, monkeypatch, "account", "suspend", format_id(IdPrefix.ACCOUNT, account), "--reason",
                    "abuse report") == 0  # fmt: skip
    rest, mcp = anyio.run(calls)
    for response in (rest, mcp):
        assert response.status_code == 403, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["type"].endswith("/account-suspended")


# ---- a citation does only what its request asks for (§2.9 "Effects available", §8.10) -------------------------------


@pytest.mark.parametrize(
    ("kind", "effect", "argv"),
    [
        ("publisher_request", "ai_off", ("outlet", "flag", GAZETTE, "blurb_off", "on", "--reason", R)),
        ("publisher_request", "blurb_off", ("outlet", "flag", GAZETTE, "crawl_blocked", "on", "--reason", R)),
        ("publisher_request", "remove", ("suppression", "apply", "--host", GAZETTE, "--effect", "ai_off", "--basis",
                                         "publisher_request", "--reason", R)),
        ("privacy_request", None, ("suppression", "apply", "--document", "{doc}", "--effect", "ai_off", "--basis",
                                   "privacy_request", "--reason", R)),
        ("ai_output_report", None, ("outlet", "flag", GAZETTE, "blurb_off", "on", "--reason", R)),
        ("ai_output_report", None, ("suppression", "apply", "--document", "{doc}", "--effect", "remove", "--basis",
                                    "policy", "--reason", R)),
    ],
)  # fmt: skip
def test_a_citation_for_an_effect_its_request_does_not_ask_for_is_refused_and_writes_nothing(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], *, kind: str,
    effect: str | None, argv: tuple[str, ...],
) -> None:  # fmt: skip
    """REQ-B2-22, REQ-C6-28: a publisher request is cited only for the effect it recorded, a privacy request only for
    ``remove``, an AI-output report only for ``ai_off`` or ``summary_disabled``."""
    subs = _documents(Env(db, conn, monkeypatch))
    ref = publisher_request(conn, effect=effect) if effect else legal_row(conn, kind)
    before = last_audit_id(conn)
    outlets = conn.execute("SELECT * FROM outlets ORDER BY domain").fetchall()
    capfd.readouterr()
    assert es_admin(db, monkeypatch, *(a.format(**subs) for a in argv), "--request", ref) == 1
    assert f"request {ref}: a {kind} asks for" in capfd.readouterr().err
    assert audits_since(conn, before) == []
    assert scalar(conn, "SELECT count(*) FROM suppressions") == 0
    assert conn.execute("SELECT * FROM outlets ORDER BY domain").fetchall() == outlets
    assert scalar(conn, "SELECT cardinality(suppression_ids) FROM legal_requests") == 0


@pytest.mark.parametrize(
    ("kind", "effect", "argv"),
    [
        ("ai_output_report", None, ("outlet", "flag", GAZETTE, "summary_disabled", "on", "--reason", R)),
        ("ai_output_report", None, ("suppression", "apply", "--document", "{doc}", "--effect", "ai_off", "--basis",
                                    "policy", "--reason", R)),
        ("privacy_request", None, ("suppression", "apply", "--document", "{doc}", "--effect", "remove", "--basis",
                                   "privacy_request", "--reason", R)),
        ("publisher_request", "ai_off", ("suppression", "apply", "--host", GAZETTE, "--effect", "ai_off", "--basis",
                                         "publisher_request", "--reason", R)),
        ("other", None, ("outlet", "flag", GAZETTE, "crawl_blocked", "on", "--reason", R)),
    ],
)  # fmt: skip
def test_a_citation_for_an_effect_its_request_asks_for_is_accepted(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, *, kind: str, effect: str | None,
    argv: tuple[str, ...],
) -> None:  # fmt: skip
    subs = _documents(Env(db, conn, monkeypatch))
    ref = publisher_request(conn, effect=effect) if effect else legal_row(conn, kind)
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, *(a.format(**subs) for a in argv), "--request", ref) == 0
    [row] = audits_since(conn, before)
    assert row[5]["request_ref"] == ref


# ---- a safety record that cannot be saved ----------------------------------------------------------------------------


def test_a_suppression_whose_safety_record_cannot_be_saved_exits_1_with_the_error_and_writes_nothing(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """§8.12: "A command that writes a safety record fails when the upload fails" (Part 03 §3.11): the suppression,
    its effect and its audit row roll back, and the command exits 1 with the error, not a traceback."""
    subs = _documents(Env(db, conn, monkeypatch))
    install_store(FlakyStore(tmp_path))  # the bucket unreachable
    summaries = scalar(conn, "SELECT count(*) FROM summaries")
    before = last_audit_id(conn)
    capfd.readouterr()
    code = es_admin(db, monkeypatch, "suppression", "apply", "--document", subs["doc"], "--effect", "ai_off",
                    "--basis", "policy", "--reason", R)  # fmt: skip
    err = capfd.readouterr().err
    assert code == 1
    assert "the suppress safety record could not be saved" in err and "Traceback" not in err
    assert scalar(conn, "SELECT count(*) FROM suppressions") == 0
    assert scalar(conn, "SELECT count(*) FROM summaries") == summaries
    assert scalar(conn, "SELECT ai_input::text FROM documents WHERE url_key = %s", [DOCUMENTS["a"][1]]) == "allow"
    assert audits_since(conn, before) == []
    assert scalar(conn, "SELECT count(*) FROM ops_journal") == 0


# ---- legal add --received ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "stored"),
    [("2026-03-04T05:06:07", datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)),
     ("2026-03-04T05:06:07+02:00", datetime(2026, 3, 4, 3, 6, 7, tzinfo=UTC))],
)  # fmt: skip
def test_legal_add_received_without_an_offset_is_read_as_utc(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, given: str, stored: datetime
) -> None:
    conn.execute("SET TIME ZONE 'America/New_York'")  # the reading session's zone changes nothing
    assert es_admin(db, monkeypatch, "legal", "add", "--kind", "other", "--received", given) == 0
    assert scalar(conn, "SELECT received_at FROM legal_requests") == stored
