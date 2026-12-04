"""The instrumented-client hook (M1.5's "Tests to write"; M1.6a reuses it): fail a test when a database transaction is
open while a Voyage call is made (spec Part 05 §5.1.3: "No transaction is open" around steps 3 and 8; REQ-C1-07).

``NoOpenTransaction(dsn)`` is passed to FakeVoyage as ``before_call``. At each call it asks the server, on a connection
of its own, whether any other session of the test database is inside a transaction; it records each finding in
``violations`` and raises, so a call site that swallows vendor errors (the query path degrades instead of failing)
still leaves the finding for the test to assert on.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import psycopg

__all__ = ["NoOpenTransaction"]

_OPEN = """
SELECT count(*) FROM pg_stat_activity
 WHERE datname = current_database() AND pid <> pg_backend_pid() AND backend_type = 'client backend'
   AND (state LIKE 'idle in transaction%' OR (state = 'active' AND xact_start IS NOT NULL AND query NOT LIKE 'LISTEN%'))
"""


@dataclass
class NoOpenTransaction:
    dsn: str
    calls: int = 0
    violations: list[int] = field(default_factory=list)

    def __call__(self) -> None:
        self.calls += 1
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            row = conn.execute(_OPEN).fetchone()
        open_now = int(row[0]) if row else 0
        if open_now:
            self.violations.append(open_now)
            raise AssertionError(f"{open_now} transaction(s) open during a Voyage call (Part 05 §5.1.3)")
