"""``es-ops-check``: the host half of the ops check (Part 09 §9.11 "The ops check", §9.2; REQ-D1-27, REQ-C1-29,
REQ-C6-32; ADR-075).

``es-ops-check.timer`` runs it every 60 s: the host sees what a dead worker cannot report. Each breached row prints one
``ops.alert`` line (``es.obs.ops_alert.alert_line``) on standard output, at most once an hour per check (``edge-mode``
once a day), the throttle kept in ``STATE`` between runs. A row whose source cannot be read is breached under its own
id with ``"error": true``: a check that cannot look is never a silent pass. Rows, in §9.11's order:

=====================================  ================================================================================
``data-disk``; ``boot-disk``           ``/srv`` ≥ 70%; ``/`` ≥ 80% used
``snapshot-age``; ``userstate-age``    the newest snapshot older than 6 h; the newest user-state manifest older than 2 h
``snapshot-old``; ``disk-detached``    any snapshot, or a disk attached to nothing, older than 13 days (O2)
``control-file``                       ``control/gcp-budget.json`` missing, written over 24 h ago, or its fetch failing
                                       for 1 h; the fetch itself runs every 5 min (§9.2) into ``CONTROL_FILE``
``v1-5xx``                             > 2% of ``/v1`` request lines 5xx over 10 min, weighted by ``sample_rate``, at
                                       least 20 requests (the api container's journal)
``gate-closed``; ``worker-heartbeat``  ``/healthz`` not ok for > 5 min; ``worker_heartbeat_age_s`` > 180
``cert-days-left``                     < 10 days, from the certificate in the proxy's store (§9.3) of the issuer
                                       ``ES_ACME_DIR`` selects, never another issuer's (ADR-087)
``egress-half``; ``egress-shut``       the month's bytes ≥ 30 GiB, once a month with the ten top sources; the port
                                       shut by the month's ceiling (60 GiB unless raised) (§9.7; ADR-076)
``edge-flood``                         the drop counters up > 10,000 within 5 min, or conntrack above 80% of its max
``edge-mode``                          ``shut`` for more than 24 h; then daily
``block-old``                          a host block older than 30 days (the GCP rule's half: D-M4c.3b-1)
=====================================  ================================================================================

Each run also writes its readings to ``READINGS`` (tmpfs, mounted read-only in ``api``), which the trigger-values
report quotes (``es.ops.triggers``). Standard library, ``es.clock`` and the two ``es`` modules the host carries.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from es.clock import Clock
from es.obs.ops_alert import Throttle, alert_line
from es.ops.control_file import CONTROL_FILE, ControlFileError, parse_control
from es_host.edge_status import EDGE_STATUS, STALE_AFTER, EdgeStatus, parse_edge_status
from es_host.probe import HOST_ENV, acme_directory

__all__ = ["READINGS", "STATE", "Breach", "HostCheck", "Sources", "fivexx_rate"]

STATE = Path("/var/lib/es/ops-check/state.json")
READINGS = Path("/run/es/ops/host.json")
GIB = 1 << 30
DAY = timedelta(days=1)
_INTERVALS = {"edge-mode": DAY}  # §9.11: "then daily"


@dataclass(frozen=True)
class Breach:
    check: str
    fields: dict[str, int | float | bool | str] = field(default_factory=dict)  # a string is an id (alert_line)


class Sources(Protocol):
    """What the host half reads; ``VmSources`` on the VM, fakes in the tests."""

    def disk_used(self, path: str) -> float: ...  # fraction used
    def snapshots(self) -> list[datetime]: ...  # creation times
    def detached_disks(self) -> list[datetime]: ...  # last detach (or creation) times of disks attached to nothing
    def newest_userstate(self) -> datetime | None: ...  # creation of the newest userstate/manifests/ object
    def fetch_control(self) -> bytes: ...  # control/gcp-budget.json from the control bucket; raises on failure
    def request_lines(self, minutes: int) -> Iterable[str]: ...  # the api container's journal lines
    def healthz(self) -> dict[str, Any] | None: ...  # the 200 body, or None for any other answer
    def cert_not_after(self) -> datetime | None: ...  # the active issuer's certificate end (certificate_end)
    def edge_status(self) -> bytes: ...  # EDGE_STATUS's content; raises when missing


def fivexx_rate(lines: Iterable[str]) -> tuple[float, float]:
    """(weighted ``/v1`` requests, weighted 5xx) over request lines; a sampled line counts ``1 / sample_rate``."""
    total = errors = 0.0
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not str(entry.get("route") or "").startswith("/v1"):
            continue
        status, rate = entry.get("status"), entry.get("sample_rate", 1)
        weight = 1 / rate if isinstance(rate, int | float) and 0 < rate <= 1 else 1.0
        total += weight
        if isinstance(status, int) and status >= 500:
            errors += weight
    return total, errors


class HostCheck:
    def __init__(
        self, sources: Sources, clock: Clock, state: dict[str, Any] | None = None, control: Path = CONTROL_FILE
    ):
        self.sources = sources
        self.clock = clock
        self.state = state or {}
        self.control = control
        self.throttle = Throttle.load(self.state.get("alerted"), _INTERVALS)
        self.readings: dict[str, Any] = {}

    def _at(self, key: str) -> datetime | None:
        value = self.state.get(key)
        return datetime.fromisoformat(value) if isinstance(value, str) else None

    def _set(self, key: str, at: datetime | None) -> None:
        if at is None:
            self.state.pop(key, None)
        else:
            self.state[key] = at.isoformat()

    def run(self, out: Callable[[str], None]) -> list[Breach]:
        """Every row; prints each due breach's line through ``out``; returns every breach (throttled or not)."""
        now = self.clock.now()
        rows = (self.disks, self.snapshots, self.userstate, self.control_file, self.fivexx, self.health, self.cert,
                self.edge)  # fmt: skip
        found: list[Breach] = []
        for row in rows:
            try:
                found += row(now)
            except Exception as exc:
                found.append(Breach(f"{row.__name__}-unreadable", {"error": True}))
                self.readings[f"{row.__name__}_error"] = type(exc).__name__
        for breach in found:
            if self.throttle.due(breach.check, now):
                out(alert_line(breach.check, "host", breach.fields))
        self.state["alerted"] = self.throttle.dump()
        self.readings["at"] = now.isoformat()
        return found

    def disks(self, now: datetime) -> list[Breach]:
        self.readings["cpu_load_15m"] = round(os.getloadavg()[2] / (os.cpu_count() or 1), 3)  # §11.11.1 "CPU"
        found = []
        for check, path, bound in (("data-disk", "/srv", 0.70), ("boot-disk", "/", 0.80)):
            used = self.sources.disk_used(path)
            self.readings[check.replace("-", "_") + "_used"] = round(used, 4)
            if used >= bound:
                found.append(Breach(check, {"used": round(used, 4), "threshold": bound}))
        return found

    def snapshots(self, now: datetime) -> list[Breach]:
        taken, detached = self.sources.snapshots(), self.sources.detached_disks()
        found = []
        newest = max(taken, default=None)
        if newest is None or now - newest > timedelta(hours=6):
            found.append(
                Breach("snapshot-age", {"hours": round((now - newest) / timedelta(hours=1), 1)} if newest else {})
            )
        if any(now - t > timedelta(days=13) for t in taken):
            found.append(Breach("snapshot-old", {"count": sum(now - t > timedelta(days=13) for t in taken)}))
        if any(now - t > timedelta(days=13) for t in detached):
            found.append(Breach("disk-detached", {"count": sum(now - t > timedelta(days=13) for t in detached)}))
        return found

    def userstate(self, now: datetime) -> list[Breach]:
        newest = self.sources.newest_userstate()
        if newest is not None and now - newest <= timedelta(hours=2):
            return []
        return [Breach("userstate-age", {"hours": round((now - newest) / timedelta(hours=1), 1)} if newest else {})]

    def control_file(self, now: datetime) -> list[Breach]:
        """The fetch every 5 minutes (§9.2), and at once when the file is absent (``/run`` is empty after a reboot,
        while the state file keeps the last try), then the file's three conditions."""
        tried = self._at("control_tried")
        if tried is None or now - tried >= timedelta(minutes=5) or not self.control.exists():
            self._set("control_tried", now)
            try:
                raw = self.sources.fetch_control()
                parse_control(raw)  # a malformed object is a failed fetch: the last good file stays
                _replace(self.control, raw)
                self._set("control_failing_since", None)
            except Exception:
                if self._at("control_failing_since") is None:
                    self._set("control_failing_since", now)
        failing = self._at("control_failing_since")
        try:
            reading = parse_control(self.control.read_bytes())
        except (OSError, ControlFileError):
            return [Breach("control-file", {"missing": True})]
        self.readings["gcp_ratio"] = reading.ratio
        if reading.age(now) > DAY:
            return [Breach("control-file", {"hours": round(reading.age(now) / timedelta(hours=1), 1)})]
        if failing is not None and now - failing >= timedelta(hours=1):
            return [Breach("control-file", {"fetch_failing": True})]
        return []

    def fivexx(self, now: datetime) -> list[Breach]:
        total, errors = fivexx_rate(self.sources.request_lines(10))
        self.readings["v1_requests_10m"] = round(total, 1)
        if total >= 20 and errors > 0.02 * total:
            return [Breach("v1-5xx", {"rate": round(errors / total, 4), "requests": round(total, 1)})]
        return []

    def health(self, now: datetime) -> list[Breach]:
        body = self.sources.healthz()
        if body is None or body.get("status") != "ok":
            since = self._at("gate_closed_since") or now
            self._set("gate_closed_since", since)
            return (
                [Breach("gate-closed", {"seconds": int((now - since).total_seconds())})]
                if now - since > timedelta(minutes=5)
                else []
            )
        self._set("gate_closed_since", None)
        age = body.get("worker_heartbeat_age_s")
        self.readings["worker_heartbeat_age_s"] = age
        if age is None or (isinstance(age, int | float) and age > 180):
            return [Breach("worker-heartbeat", {"seconds": age} if isinstance(age, int | float) else {})]
        return []

    def cert(self, now: datetime) -> list[Breach]:
        end = self.sources.cert_not_after()
        if end is None:
            return [Breach("cert-days-left", {"missing": True})]
        days = (end - now) / DAY
        self.readings["cert_days_left"] = round(days, 1)
        return [Breach("cert-days-left", {"days": round(days, 1)})] if days < 10 else []

    def edge(self, now: datetime) -> list[Breach]:
        status = parse_edge_status(self.sources.edge_status())
        if now - status.written_at > STALE_AFTER:
            raise RuntimeError("the edge status is stale")
        found = self._egress(now, status) + self._flood(now, status)
        if status.mode == "shut" and now - status.mode_since > DAY:
            found.append(Breach("edge-mode", {"hours": round((now - status.mode_since) / timedelta(hours=1), 1)}))
        old = [b for b in status.blocks if now - b.since > timedelta(days=30)]
        if old:
            found.append(Breach("block-old", {"count": len(old)}))
        return found

    def _egress(self, now: datetime, status: EdgeStatus) -> list[Breach]:
        """§9.7: ``egress-shut`` while the month's ceiling holds the port shut (60 GiB, or the ceiling ``resume``
        raised); ``egress-half`` once a month at 30 GiB, naming the ten sources with the most reply bytes (ADR-076)."""
        if status.month != now.strftime("%Y-%m"):
            return []  # a counter of the month before, not yet turned over by es-edge: nothing to read for this one
        self.readings["egress_month_bytes"] = status.month_bytes
        gib = round(status.month_bytes / GIB, 2)
        if status.mode == "shut" and status.shut_by == "ceiling":
            return [Breach("egress-shut", {"gib": gib, "ceiling_gib": round(status.ceiling_bytes / GIB, 2)})]
        if status.month_bytes >= 30 * GIB and self.state.get("egress_half_month") != status.month:
            self.state["egress_half_month"] = status.month  # once a month (§9.7), not once an hour
            sources = {f"src{i}": address for i, address in enumerate(status.top_sources[:10], 1)}
            return [Breach("egress-half", {"gib": gib, **sources})]
        return []

    def _flood(self, now: datetime, status: EdgeStatus) -> list[Breach]:
        samples = [(datetime.fromisoformat(t), n) for t, n in self.state.get("drops", [])]
        samples = [(t, n) for t, n in samples if now - t <= timedelta(minutes=5)] + [(now, status.drops)]
        self.state["drops"] = [(t.isoformat(), n) for t, n in samples]
        base = min((n for _, n in samples[:-1] if n <= status.drops), default=status.drops)  # a reload resets them
        rise = status.drops - base
        ratio = status.conntrack_count / status.conntrack_max if status.conntrack_max else 0.0
        floods = [t for t in self.state.get("floods", []) if now - datetime.fromisoformat(t) <= timedelta(days=30)]
        breached = rise > 10_000 or ratio > 0.80
        if breached and (not floods or now - datetime.fromisoformat(floods[-1]) > timedelta(hours=1)):
            floods.append(now.isoformat())  # §11.11.1 "Floods": the episodes of 30 days, an hour apart at least
        self.state["floods"] = floods
        self.readings.update(edge_drops_5m=rise, conntrack_ratio=round(ratio, 4), floods_30d=len(floods))
        return [Breach("edge-flood", {"drops_5m": rise, "conntrack_ratio": round(ratio, 4)})] if breached else []


def _replace(path: Path, raw: bytes, uid: int = 10001) -> None:
    """Atomic, mode 0444 (``api`` and the worker read it through a read-only mount)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.new")
    temporary.write_bytes(raw)
    temporary.chmod(0o444)
    if os.geteuid() == 0:
        os.chown(temporary, uid, uid)
    temporary.replace(path)


# ---- the VM's sources (M4c.10 runs them there) --------------------------------------------------------------------

_METADATA = "http://metadata.google.internal/computeMetadata/v1"
_COMPUTE = "https://compute.googleapis.com/compute/v1"
_STORAGE = "https://storage.googleapis.com/storage/v1"
API_CONTAINER = "es-api-1"  # compose.prod.yaml's project `es`, service `api`
CERT_STORE = Path("/var/lib/es/caddy/caddy/certificates")  # /data/caddy/certificates in the proxy (§9.3; ADR-076)
_UNSAFE = re.compile(r"[^\w@.-]", re.ASCII)  # certmagic's safeKeyRE (Go's \w is ASCII)
_SAFE_REPLACE = ((" ", "_"), ("+", "_plus_"), ("*", "wildcard_"), (":", "-"), ("..", ""))


def _safe(key: str) -> str:
    r"""certmagic v0.25.6 ``KeyBuilder.Safe`` (storage.go): lower-cased, trimmed, five replacements, then every
    character outside ``[\w@.-]`` removed. Go's ``strings.NewReplacer`` replaces left to right without overlap, as
    one pass of the alternation below does."""
    key = key.lower().strip()
    table = dict(_SAFE_REPLACE)
    key = re.sub("|".join(re.escape(old) for old, _ in _SAFE_REPLACE), lambda m: table[m.group(0)], key)
    return _UNSAFE.sub("", key)


def issuer_folder(directory: str) -> str:
    r"""The folder of the proxy's certificate store that holds certificates from the ACME ``directory``: Caddy 2.11.9
    (certmagic v0.25.6) names it ``Safe(issuerKey(CA))``, where ``ACMEIssuer.issuerKey`` (acmeissuer.go) is the URL's
    host, then ``-`` and its path with every ``/`` and ``\`` made ``-`` and ``-`` trimmed, when that is not empty
    (ADR-087). ``https://acme-v02.api.letsencrypt.org/directory`` → ``acme-v02.api.letsencrypt.org-directory``."""
    key = directory
    with contextlib.suppress(ValueError):
        parts = urllib.parse.urlsplit(directory)
        key = parts.netloc.rpartition("@")[2]  # Go's URL.Host: host[:port], no user information
        path = urllib.parse.unquote(parts.path).replace("/", "-").replace("\\", "-").strip("-")
        if path:
            key += "-" + path
    return _safe(key)


def active_certificate(store: Path, host: str, host_env: Path | None = None) -> Path:
    """The certificate of ``host`` from the issuer ``ES_ACME_DIR`` selects (``es_host.probe.acme_directory``, so the
    probe and this check agree on the CA): ``<store>/<issuer folder>/<host>/<host>.crt``. Another issuer's folder is
    never read (§9.11's ``cert-days-left`` row; D-M4c.10-5)."""
    return store / issuer_folder(acme_directory(host_env or HOST_ENV)) / _safe(host) / f"{_safe(host)}.crt"


def certificate_end(store: Path, host: str, end_of: Callable[[Path], datetime], host_env: Path | None = None
                    ) -> datetime | None:  # fmt: skip
    """The active issuer's certificate end (``end_of`` reads a file's notAfter), or None when that file is absent."""
    cert = active_certificate(store, host, host_env)
    return end_of(cert) if cert.is_file() else None


def _openssl_end(cert: Path) -> datetime:  # pragma: no cover - the VM's openssl
    done = subprocess.run(["/usr/bin/openssl", "x509", "-noout", "-enddate", "-in", str(cert)],  # noqa: S603
                          capture_output=True, text=True, check=True, timeout=10)  # fmt: skip
    text = done.stdout.strip().removeprefix("notAfter=")
    return datetime.strptime(text, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)


class VmSources:  # pragma: no cover - the VM's transports; M4c.10 runs them there
    def __init__(self, public_host: str) -> None:
        self.public_host = public_host
        flavor = {"Metadata-Flavor": "Google"}
        self.project = self._get(f"{_METADATA}/project/project-id", flavor).decode().strip()
        self.zone = self._get(f"{_METADATA}/instance/zone", flavor).decode().strip().rsplit("/", 1)[-1]
        grant = json.loads(self._get(f"{_METADATA}/instance/service-accounts/default/token", flavor))
        self._auth = {"Authorization": f"Bearer {grant['access_token']}"}

    @staticmethod
    def _get(url: str, headers: dict[str, str]) -> bytes:
        if not url.startswith((_METADATA + "/", _COMPUTE + "/", _STORAGE + "/")):
            raise ValueError("host not allowed")  # I-16: three hosts, pinned
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as response:  # noqa: S310
            return bytes(response.read())

    def _items(self, url: str) -> list[dict[str, Any]]:
        items, page = [], ""
        while True:
            sep = "&" if "?" in url else "?"
            body = json.loads(
                self._get(url + (f"{sep}pageToken={urllib.parse.quote(page)}" if page else ""), self._auth)
            )
            items += body.get("items", [])
            page = body.get("nextPageToken", "")
            if not page:
                return items

    def disk_used(self, path: str) -> float:
        usage = shutil.disk_usage(path)
        return usage.used / usage.total

    def snapshots(self) -> list[datetime]:
        return [
            datetime.fromisoformat(i["creationTimestamp"])
            for i in self._items(f"{_COMPUTE}/projects/{self.project}/global/snapshots")
        ]

    def detached_disks(self) -> list[datetime]:
        disks = self._items(f"{_COMPUTE}/projects/{self.project}/zones/{self.zone}/disks")
        return [
            datetime.fromisoformat(d.get("lastDetachTimestamp") or d["creationTimestamp"])
            for d in disks
            if not d.get("users")
        ]

    def newest_userstate(self) -> datetime | None:
        bucket = urllib.parse.quote(f"{self.project}-es-backup", safe="")
        objects = self._items(
            f"{_STORAGE}/b/{bucket}/o?prefix=userstate/manifests/&fields=items(name,timeCreated),nextPageToken"
        )
        return max((datetime.fromisoformat(o["timeCreated"]) for o in objects), default=None)

    def fetch_control(self) -> bytes:
        bucket = urllib.parse.quote(f"{self.project}-es-control", safe="")
        return self._get(
            f"{_STORAGE}/b/{bucket}/o/{urllib.parse.quote('control/gcp-budget.json', safe='')}?alt=media", self._auth
        )

    def request_lines(self, minutes: int) -> Iterable[str]:
        done = subprocess.run(  # noqa: S603
            [
                "/usr/bin/journalctl",
                "--quiet",
                "--output=cat",
                f"--since=-{minutes}min",
                f"CONTAINER_NAME={API_CONTAINER}",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        return done.stdout.splitlines()

    def healthz(self) -> dict[str, Any] | None:
        context = ssl.create_default_context()  # the probe's own path: the public name, from the VM (§9.6)
        request = urllib.request.Request(f"https://{self.public_host}/healthz")
        try:
            with urllib.request.urlopen(request, timeout=5, context=context) as response:  # noqa: S310
                body = json.loads(response.read())
        except (OSError, ValueError):
            return None
        return body if isinstance(body, dict) else None

    def cert_not_after(self) -> datetime | None:  # pragma: no cover - unit-tested on a scratch store (ADR-087)
        return certificate_end(CERT_STORE, self.public_host, _openssl_end)

    def edge_status(self) -> bytes:
        return EDGE_STATUS.read_bytes()


def main() -> int:  # pragma: no cover - the VM's entry (es-ops-check.service)
    from es.clock import SYSTEM_CLOCK  # noqa: PLC0415  # the wall clock only in the VM's entry
    from es.config.brand import BRAND  # noqa: PLC0415  # /opt/es/host/lib/config/brand.toml (install.sh)

    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        state = {}
    check = HostCheck(VmSources(BRAND.public_host), SYSTEM_CLOCK, state if isinstance(state, dict) else {})
    check.run(lambda line: print(line, flush=True))
    for path, value in ((STATE, check.state), (READINGS, check.readings)):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.new")
        temporary.write_text(json.dumps(value, sort_keys=True))
        temporary.chmod(0o444 if path == READINGS else 0o600)
        temporary.replace(path)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
