"""The synthetic corpus the EP-02, EP-03 and EP-04 tests share (M2.1), behind the production registry with
FakeVoyage clients that must stay unused and a ``FakeClock`` for the frozen sets. Synthetic text only (I-6)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from es.api.app import create_app
from es.clock import FakeClock
from tests.db.search_rows import Doc, outlet
from tests.fakes.voyage import FakeVoyage
from tests.support.api import NOW, client, fixture_keys
from tests.support.database import Database
from tests.support.documents import BODY, FIXTURE_VERSIONS
from tests.support.pipeline import record_opt_out, run
from tests.support.search import scalar, search_services

__all__ = ["World", "world_of"]


@dataclass
class World:
    """A synthetic corpus behind the production registry: FakeVoyage clients that must stay unused, a ``FakeClock``
    for the frozen sets, the summary versions a test plants rows under (``FIXTURE_VERSIONS``)."""

    db: Database
    app: Any
    clock: FakeClock
    embed: FakeVoyage
    rerank: FakeVoyage
    now: datetime
    outlets: dict[str, UUID]
    docs: dict[str, UUID]

    def get(self, path: str, **params: Any) -> Any:
        return client(self.app).get(path, params=params)

    def vendor_calls(self) -> int:
        return len(self.embed.calls) + len(self.rerank.calls)


def world_of(db: Database) -> World:
    """The corpus the EP-02, EP-03 and EP-04 tests share (every document live and embedded unless named):

    - ``alpha.example``: ``a0`` to ``a11``, harbor ferry stories an hour apart;
    - ``beta.example``: ``b0`` (canonical) and ``gamma.example``: ``g0`` (its copy), one syndication group;
      ``b1`` (canonical) and ``g1`` (copy), a second group; ``b_old`` 20 days back;
    - ``gamma.example``: ``g_rail``, an unrelated story; ``g_bare``, live without a vector;
    - ``delta.example``: ``d_pending``, stored and never published.
    """
    from tests.db.test_search_pipeline import group, put

    run(record_opt_out(db.dsn))
    docs: dict[str, UUID] = {}
    with db.connect() as conn:
        now: datetime = scalar(conn, "SELECT now()")
        outlets = {n: outlet(conn, f"{n}.example") for n in ("alpha", "beta", "gamma", "delta")}

        def one(key: str, name: str, title: str, ago: timedelta, **kwargs: Any) -> None:
            [docs[key]] = put(conn, outlets[name], [Doc(title, now - ago, BODY)], **kwargs)

        for i in range(12):
            one(f"a{i}", "alpha", f"Harbor ferry timetable change {i}", timedelta(hours=i + 1))
        one("b0", "beta", "Harbor ferry timetable change shared", timedelta(hours=2))
        one("g0", "gamma", "Harbor ferry timetable change shared copy", timedelta(hours=2))
        one("b1", "beta", "Harbor ferry timetable change second shared", timedelta(hours=3))
        one("g1", "gamma", "Harbor ferry timetable change second shared copy", timedelta(hours=3))
        one("b_old", "beta", "Harbor ferry timetable change archive", timedelta(days=20))
        one("g_rail", "gamma", "Mountain rail timetable", timedelta(hours=2))
        one("g_bare", "gamma", "Harbor ferry timetable change unembedded", timedelta(hours=4), vectors=False)
        one("d_pending", "delta", "Harbor ferry timetable change pending", timedelta(hours=1), live=False)
        group(conn, [docs["b0"], docs["g0"]], docs["b0"])
        group(conn, [docs["b1"], docs["g1"]], docs["b1"])
    clock, embed, rerank = FakeClock(NOW), FakeVoyage(), FakeVoyage()
    services = replace(
        search_services(db.dsn, clock=clock, embed=embed, rerank=rerank), summary_versions=FIXTURE_VERSIONS
    )
    app = create_app(clock=clock, keys=fixture_keys(), services=services)
    return World(db, app, clock, embed, rerank, now, outlets, docs)
