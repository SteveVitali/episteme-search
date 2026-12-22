"""Helpers for the console's sign-in tests against Postgres (M4b.1): the application as ``production_app`` builds it
(the key store and the console on one autocommit pool as ``es_api``), with FakeGitHub behind the product's own
``GitHubClient`` and its host pin; a browser that keeps cookies over ``https`` from a global address and follows no
redirect; and the steps a person takes (start, approve at GitHub, callback, accept).

``signup_open`` is set only through the audited write path (``es.ops.policy.set_policy``, §11.5.3), and the Terms
version through the seed (``es.config.policy.seed_policy``, the other allowed writer), since its command is M4b.3's.
Keys are synthetic (not secrets); identities are invented.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import psycopg
from fastapi import FastAPI
from psycopg_pool import AsyncConnectionPool
from starlette.testclient import TestClient

from es.api.app import create_app
from es.clock import Clock
from es.config.policy import seed_policy
from es.config.quotas import Quotas, load_quotas
from es.console.signin import Console
from es.ops.policy import set_policy
from es.shell.keys import PgKeyStore
from es.vendors.github import GitHubClient
from tests.fakes.github import CREDENTIALS, FakeGitHub
from tests.support.api import fixture_entries
from tests.support.database import Database
from tests.support.shell import IP_KEY, V4, api_dsn, connect

__all__ = [
    "COOKIE_KEY",
    "IDENTITY_KEY",
    "SAME_ORIGIN",
    "TERMS",
    "accept",
    "browser",
    "callback_url",
    "console_app",
    "open_signup",
    "sign_in",
]

COOKIE_KEY = b"fixture-cookie-key-not-a-secret0"
IDENTITY_KEY = b"fixture-identity-key-not-secret0"
TERMS = {"current": "2026-12-01", "required": "2026-12-01", "next": None, "next_effective_at": None}
SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}


class _Pool:
    """The API's pool, opened afresh by each lifespan (each browser here is a TestClient, which runs the lifespan): a
    psycopg pool cannot be reopened once closed."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.pool: AsyncConnectionPool[Any] | None = None

    def connection(self) -> Any:
        assert self.pool is not None, "used outside the application's lifespan"
        return self.pool.connection()

    @asynccontextmanager
    async def lifespan(self, _: FastAPI) -> AsyncIterator[None]:
        self.pool = AsyncConnectionPool(api_dsn(self.db), min_size=1, max_size=2, open=False,
                                        kwargs={"autocommit": True})  # fmt: skip
        await self.pool.open(wait=True)
        try:
            yield
        finally:
            await self.pool.close()


def console_app(
    db: Database, fake: FakeGitHub, clock: Clock, *, quotas: Quotas | None = None, console: bool = True
) -> FastAPI:
    pool = _Pool(db)
    backend = Console(
        pool.connection, COOKIE_KEY, IDENTITY_KEY, IP_KEY, github=lambda: GitHubClient.over(CREDENTIALS, fake),
        quotas=quotas or load_quotas(), clock=clock,
    )  # fmt: skip
    return create_app(
        clock=clock, registry=fixture_entries(), keys=PgKeyStore(pool), ip_key=IP_KEY,  # type: ignore[arg-type]
        lifespan=pool.lifespan, console=backend if console else None,
    )  # fmt: skip


def browser(app: FastAPI, address: str = V4) -> TestClient:
    """A person's browser: cookies kept, redirects not followed, over https from ``address``."""
    return TestClient(
        app, client=(address, 40000), base_url="https://testserver", raise_server_exceptions=False,
        follow_redirects=False,
    )  # fmt: skip


def callback_url(query: dict[str, str]) -> str:
    return "/auth/github/callback?" + "&".join(f"{k}={v}" for k, v in query.items())


def sign_in(client: TestClient, fake: FakeGitHub, *, extra: str = "") -> httpx2.Response:
    """Start, approve at GitHub, return to the callback: the callback's response."""
    started = client.get("/auth/github/start")
    assert started.status_code == 303, started.text
    query = fake.authorize(started.headers["location"])
    return client.get(callback_url(query) + extra)


def accept(client: TestClient, response: httpx2.Response, *, age: bool = True, terms: bool = True) -> httpx2.Response:
    """Submit the sign-up form ``response`` rendered, with the boxes as given."""
    csrf = response.text.split('name="csrf" value="', 1)[1].split('"', 1)[0]
    form = {"csrf": csrf} | ({"age": "yes"} if age else {}) | ({"terms": "yes"} if terms else {})
    return client.post("/signup/accept", data=form, headers=SAME_ORIGIN)


def open_signup(db: Database, *, min_age_days: int | None = None) -> None:
    """``signup_open = true`` through the audited path, and the launch Terms version through the seed."""

    async def body() -> None:
        async with await connect(api_dsn(db)) as conn:
            await set_policy(conn, "signup_open", True, actor="test", reason="sign-up tests")
            if min_age_days is not None:
                await set_policy(conn, "signup_min_github_age_days", min_age_days, actor="test", reason="age tests")

    asyncio.run(body())
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        seed_policy(conn, {"terms_version": TERMS})
