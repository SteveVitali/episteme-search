"""``es-db-roles``: the application roles' passwords from ``es-db`` (Part 09 §9.8 ``es-db`` row; RB-6; D-M1.2a-1).

Migration 0002 creates ``es_api`` and ``es_worker`` without a password (no secret in the repository, I-8), and the
production database refuses a TCP login without one (the db image's ``scram-sha-256`` rule). ``es-stack`` runs
``es-db-roles es_owner`` before ``migrate`` (so a new ``es-db`` version reaches the owner that ``db`` was initialized
with, ``POSTGRES_PASSWORD_FILE``) and ``es-db-roles es_api es_worker`` after it (which creates them). For each role it
reads that role's own ``es-db`` file (``/run/es/secrets/<service>/es-db``) and sets the password as a SCRAM-SHA-256
verifier computed here (RFC 7677; PostgreSQL's ``rolpassword`` form), sent on ``psql``'s standard input inside the
``db`` container as ``es_owner`` over its local socket. So no password is in an argument, a statement the server
could log, or the repository. An empty file leaves that role unchanged and fails the run, so the stack does not start
with a role it cannot log in as.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from es_host.secrets import RUN_DIR

__all__ = ["DB_CONTAINER", "ITERATIONS", "ROLES", "alter_statements", "psql_command", "scram_verifier"]

ROLES = {"es_owner": "migrate", "es_api": "api", "es_worker": "worker"}  # role -> the service whose es-db file has it
ITERATIONS = 4096  # PostgreSQL's default scram_iterations
DB_CONTAINER = "es-db-1"  # compose.prod.yaml's project `es`, service `db`


def scram_verifier(password: str, salt: bytes, iterations: int = ITERATIONS) -> str:
    """``SCRAM-SHA-256$<iterations>:<salt>$<StoredKey>:<ServerKey>``, base64, as ``ALTER ROLE … PASSWORD`` stores it."""
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    stored = hashlib.sha256(hmac.new(salted, b"Client Key", hashlib.sha256).digest()).digest()
    server = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    salt64, stored64, server64 = (base64.b64encode(raw).decode("ascii") for raw in (salt, stored, server))
    return f"SCRAM-SHA-256${iterations}:{salt64}${stored64}:{server64}"


def alter_statements(
    roles: tuple[str, ...] = tuple(ROLES), run_dir: Path = RUN_DIR, salt: Callable[[], bytes] = lambda: os.urandom(16)
) -> str:
    """The script for ``psql``: one ``ALTER ROLE … PASSWORD '<verifier>'`` per role. Raises when a file is empty."""
    lines = ["SET log_min_error_statement = panic;"]  # a failed ALTER is not logged with its verifier
    for role in roles:
        service = ROLES[role]  # KeyError: not an application role
        # As the in-process reader and the postgres image read their files: without a trailing line break.
        password = (run_dir / "secrets" / service / "es-db").read_bytes().rstrip(b"\r\n").decode("utf-8")
        if not password:
            raise ValueError(f"es-db holds no password for {role} (its {service} file is empty)")
        lines.append(f"ALTER ROLE {role} PASSWORD '{scram_verifier(password, salt())}';")
    return "\n".join(lines) + "\n"


def psql_command(container: str = DB_CONTAINER) -> list[str]:
    """``psql`` in the ``db`` container as ``es_owner`` over its local socket, the script on standard input."""
    return ["/usr/bin/docker", "exec", "-i", container, "psql", "--quiet", "--no-psqlrc", "-v", "ON_ERROR_STOP=1",
            "-U", "es_owner", "-d", "es", "-f", "-"]  # fmt: skip


def main() -> int:  # pragma: no cover - the VM's entry (es-stack: es_owner before migrate, the others after)
    roles = tuple(sys.argv[1:]) or tuple(ROLES)
    try:
        script = alter_statements(roles)
        subprocess.run(psql_command(), input=script.encode("ascii"), check=True, stdout=subprocess.DEVNULL)  # noqa: S603
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"es-db-roles: failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        return 1
    print(f"es-db-roles: set {', '.join(roles)}", flush=True)
    return 0
