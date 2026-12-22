"""Compute Engine from the VM as es-vm@: the metadata server's token and the snapshots API, standard library only.

Two hosts only (I-16): the metadata server, which on the host only root may reach (§9.4 chain ``out``), and
``compute.googleapis.com``. No key is read or written; the token lives in memory for one run.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime

from es_host.snapshot_sweep import Snapshot

__all__ = ["COMPUTE", "METADATA", "GceCompute"]

METADATA = "http://metadata.google.internal/computeMetadata/v1"
COMPUTE = "https://compute.googleapis.com/compute/v1"

type Fetch = Callable[[str, str, dict[str, str]], bytes]


def _fetch(method: str, url: str, headers: dict[str, str]) -> bytes:  # pragma: no cover - the VM's transport
    if not url.startswith((METADATA + "/", COMPUTE + "/")):
        raise ValueError("host not allowed")
    request = urllib.request.Request(url, method=method, headers=headers)  # noqa: S310  # pinned above
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        body: bytes = response.read()
        return body


class GceCompute:
    def __init__(self, project: str, token: str, fetch: Fetch = _fetch) -> None:
        self._base = f"{COMPUTE}/projects/{urllib.parse.quote(project, safe='')}/global/snapshots"
        self._headers = {"Authorization": f"Bearer {token}"}
        self._fetch = fetch

    @classmethod
    def from_metadata(cls, fetch: Fetch = _fetch) -> GceCompute:
        flavor = {"Metadata-Flavor": "Google"}
        project = fetch("GET", f"{METADATA}/project/project-id", flavor).decode("ascii").strip()
        grant = json.loads(fetch("GET", f"{METADATA}/instance/service-accounts/default/token", flavor))
        return cls(project, str(grant["access_token"]), fetch)

    def snapshots(self) -> Iterator[Snapshot]:
        page = ""
        while True:
            query = urllib.parse.urlencode({"maxResults": 500, **({"pageToken": page} if page else {})})
            body = json.loads(self._fetch("GET", f"{self._base}?{query}", self._headers))
            for item in body.get("items", []):
                yield Snapshot(str(item["name"]), datetime.fromisoformat(str(item["creationTimestamp"])))
            page = str(body.get("nextPageToken", ""))
            if not page:
                return

    def delete_snapshot(self, name: str) -> None:
        self._fetch("DELETE", f"{self._base}/{urllib.parse.quote(name, safe='')}", self._headers)
