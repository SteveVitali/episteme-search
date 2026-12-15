"""A world for the Ask tests (M3.5): the application as production builds it, admission, idempotency and metering
included, over FakeClaude, FakeVoyage and a small synthetic corpus (I-6).

``asking`` is what the registry-driven tests need for EP-06 beside their own key store: a meter whose account exists and
services that hold a Claude client."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

import psycopg

from es.api.app import create_app
from es.clock import FakeClock
from es.config.quotas import Quotas
from es.shell.idempotency import IdempotencyStore
from es.shell.keys import PgKeyStore
from es.shell.leaks import PgRevoker
from es.shell.limits import ApiRate
from es.shell.metering import QuotaMeter
from tests.db.search_rows import Doc, outlet
from tests.fakes.claude import FakeClaude, Reply, message, stream
from tests.fakes.voyage import FakeVoyage
from tests.support.claude import open_claude, spend_rows
from tests.support.database import Database
from tests.support.pipeline import record_opt_out, run
from tests.support.search import DsnConnections, as_api, search_services
from tests.support.shell import IP_KEY, db_now, make_keys

__all__ = ["BODIES", "QUESTION", "AskWorld", "ask_world", "asking", "cited", "lines", "reply"]

QUESTION = "Lakemont harbor ferry timetable changed?"  # every word is in every title, so relevance is equal
TITLE = "Lakemont harbor ferry timetable changed"
BODIES = (
    "The Lakemont board approved 14 extra sailings a week, a spokesperson said. They begin on 3 March.\n"
    "Riders had asked for a later evening boat since 2019.",
    "A second operator will run two boats on weekends. Tickets cost 4.50 dollars, up from 4 dollars.",
    "Repairs to the north pier close one berth until autumn. The board expects 1,200 fewer riders a month.",
)


def lines(*units: str) -> str:
    return "\n".join(units)


def reply(*units: str, **changes: Any) -> Reply:
    """A complete stream whose text is ``units``, one a line."""
    return stream(message(lines(*units), **changes))


def asking(
    dsn: str, account: UUID, *, fake: FakeClaude | None = None, services: Any = None, caps: Any = None
) -> dict[str, Any]:
    """``create_app``'s ``services`` and ``metering`` for an application that serves EP-06 to ``account``."""
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO accounts (account_id, github_user_id, github_login, tos_version, tos_accepted_at, "
            "eligibility_affirmed_at) VALUES (%s, 990001, 'fixture-ask', 'pre-launch', now(), now()) "
            "ON CONFLICT DO NOTHING",
            [account],
        )
    claude = open_claude(dsn, fake or FakeClaude(), caps)
    return {
        "services": replace(services or search_services(dsn), claude=claude, llm_suspension=claude.suspension),
        "metering": QuotaMeter(DsnConnections(as_api(dsn)).connection),
    }


@dataclass
class AskWorld:
    db: Database
    app: Any
    claude: FakeClaude
    embed: FakeVoyage
    rerank: FakeVoyage
    account: UUID
    key: str
    docs: dict[str, UUID]

    def ask(self, question: str = QUESTION, *, headers: Mapping[str, str] | None = None, **body: Any) -> Any:
        from tests.support.api import client

        return client(self.app, key=self.key).post(
            "/v1/ask", json={"question": question, **body}, headers=dict(headers or {})
        )

    def get(self, path: str, **params: Any) -> Any:
        from tests.support.api import client

        return client(self.app, key=self.key).get(path, params=params)

    def answered(self, *units: str, **changes: Any) -> dict[str, Any]:
        """The ``data`` of a turn whose reply is ``units``."""
        self.claude.replies.append(reply(*units, **changes))
        response = self.ask()
        assert response.status_code == 200, response.text
        data: dict[str, Any] = response.json()["data"]
        return data

    def claude_rows(self) -> list[dict[str, Any]]:
        """The turn's ``spend_calls`` rows for Claude (a retrieval writes Voyage's)."""
        return [r for r in run(spend_rows(self.db.dsn)) if r["feature"] in ("ask", "summary")]

    def wire(self, name: str) -> str:
        return f"doc_{self.docs[name]}"

    def sent(self, call: int = -1) -> str:
        """The user turn of a Messages call."""
        return str(self.claude.bodies()[call]["messages"][0]["content"])


def ask_world(
    db: Database,
    documents: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    caps: Mapping[str, int] | None = None,
    quotas: Quotas | None = None,
    github_id: int = 3501,
) -> AskWorld:
    """``documents`` are ``Doc``'s members by name, with ``outlet`` (a domain); each a ``TITLE`` story by default, an
    hour older than the one before it, so on equal relevance the order given is the rank order."""
    from tests.db.test_search_pipeline import put

    run(record_opt_out(db.dsn))
    given = documents if documents is not None else {f"d{n}": {"body": body} for n, body in enumerate(BODIES, start=1)}
    now, docs = db_now(db), {}
    outlets: dict[str, UUID] = {}
    with db.connect() as conn:
        for n, (name, members) in enumerate(given.items()):
            fields = {"title": TITLE, "published_at": now - timedelta(hours=n + 1), **members}
            domain = fields.pop("outlet", "alpha.example")
            outlets[domain] = outlets.get(domain) or outlet(conn, domain)
            [docs[name]] = put(conn, outlets[domain], [Doc(**fields)])
    account, [key] = make_keys(db, github_id)
    fake, embed, rerank = FakeClaude(), FakeVoyage(), FakeVoyage()
    conns = DsnConnections(as_api(db.dsn))
    pool = cast(Any, conns)
    clock = FakeClock(now)
    ready = asking(
        db.dsn, account, fake=fake, caps=caps, services=search_services(db.dsn, clock=clock, embed=embed, rerank=rerank)
    )
    app = create_app(
        clock=clock, keys=PgKeyStore(pool), ip_key=IP_KEY, revoker=PgRevoker(pool),
        api_rate=ApiRate(pool, IP_KEY, quotas), idempotency=IdempotencyStore(conns.connection),
        services=ready["services"], metering=QuotaMeter(conns.connection, quotas),
    )  # fmt: skip
    return AskWorld(db, app, fake, embed, rerank, account, key, docs)


def cited(data: Mapping[str, Any]) -> Sequence[str]:
    """Every ``ref_id`` of an answer, in order, without repeats."""
    return list(dict.fromkeys(c["ref_id"] for s in data["answer"]["sentences"] for c in s["citations"]))
