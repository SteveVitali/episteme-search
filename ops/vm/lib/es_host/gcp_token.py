"""``es-gcp-token``: the containers' storage token (Part 09 §9.1 "Storage from containers", O1).

Containers cannot reach the metadata server (§9.4) and no service-account key exists, so before ``es-stack`` and every
20 minutes after (``es-gcp-token.timer``) the host mints a one-hour token for es-app@ by impersonation and writes it to
``/run/es/gcp/token`` (tmpfs; mode 0400, the app uid). ``compose.prod.yaml`` mounts the directory read-only in
``migrate``, ``api`` (where ``es-admin`` runs) and ``worker``, so a replaced file is seen without a restart. The file
holds the bare access token. A run that fails leaves the old token, which expires within the hour: an upload then
fails, and so does the restriction that needed it (§9.1; Part 08 §8.12).
"""

from __future__ import annotations

import sys
from pathlib import Path

from es_host.secrets import APP_UID, RUN_DIR, replace_file

__all__ = ["LIFETIME_S", "SCOPES", "app_account", "token_path", "write_token"]

LIFETIME_S = 3600
SCOPES = ("https://www.googleapis.com/auth/devstorage.read_write",)


def app_account(project: str) -> str:
    return f"es-app@{project}.iam.gserviceaccount.com"


def token_path(run_dir: Path = RUN_DIR) -> Path:
    return run_dir / "gcp" / "token"


def write_token(token: str, run_dir: Path = RUN_DIR) -> Path:
    if not token or any(c.isspace() for c in token):
        raise ValueError("the minted token is empty or malformed")
    path = token_path(run_dir)
    replace_file(path, token.encode("ascii"), APP_UID, dir_mode=0o755)
    return path


def main() -> int:  # pragma: no cover - the VM's entry (es-gcp-token.service)
    from es_host.google import GoogleError, Session  # noqa: PLC0415

    try:
        session = Session.from_metadata()
        write_token(session.access_token(app_account(session.project), SCOPES, LIFETIME_S))
    except (GoogleError, OSError, ValueError) as exc:
        print(f"es-gcp-token: failed: {exc}", file=sys.stderr, flush=True)
        return 1
    print("es-gcp-token: written", flush=True)
    return 0
