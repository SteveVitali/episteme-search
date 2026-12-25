"""``deploy.yml``'s login to ``es-vm`` as ``ops/ci/deploy.py`` meets it, for the unit and Compose fakes (M4c.9c;
ADR-084): ``ssh-keygen``, ``es-deployer@``'s own OS Login profile (``gcloud compute os-login ssh-keys add`` and
``remove``), and plain ``ssh`` through an IAP ProxyCommand.

It models the key's state, not just the argv: a login is refused unless its ``-i`` key is the private half of a public
key imported to the profile and not yet removed, its user is the POSIX name the import answered, and a ProxyCommand is
given. ``gcloud compute ssh`` is refused as run 51837972478 was refused on ``main``: ``es-deployer@`` may not read the
project (its OS Login role is bound on the instance only). Each refusal raises as ``system_run`` does on a non-zero
exit, so a script that drops a part of the login fails its run, not only an argv pin.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["PRIVATE", "USERNAME", "OsLogin"]

USERNAME = "sa_100000000000000000042"  # synthetic: OS Login's POSIX name for a service account, sa_<uniqueId>
PRIVATE = "es-fake-private-key"  # what the fake ssh-keygen writes as a private key
PROJECTS_GET = "Required 'compute.projects.get' permission for 'projects/…'"
TTL = re.compile(r"(\d+)([smh]?)")  # gcloud's Duration, as far as the script could write it; no unit: seconds
MINUTES = {"s": 1 / 60, "": 1 / 60, "m": 1, "h": 60}


def _value(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


def _options(argv: list[str]) -> dict[str, str]:
    return dict(argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "-o")


@dataclass
class OsLogin:
    """The run key's life on the fake: its files, the profile's keys, the logins made."""

    project: str
    zone: str
    fail: Callable[[str, str], BaseException]  # (message, stdout) -> the script's CommandFailed
    username: str = USERNAME
    posix_accounts: Any = None  # the import's `loginProfile.posixAccounts`; None: one primary `username`
    answer: str | None = None  # the import's whole answer, when a test needs one that is not JSON
    guest_refuses: bool = False  # the guest's OS Login check refuses every login (a live failure AC-8 triages)
    profile: dict[str, float | None] = field(default_factory=dict)  # public key -> its TTL in minutes (None: never)
    generated: list[Path] = field(default_factory=list)  # every private key ssh-keygen wrote
    removed: list[str] = field(default_factory=list)
    logins: list[list[str]] = field(default_factory=list)  # every ssh argv that logged in
    refused: list[str] = field(default_factory=list)  # why each refused login was refused

    @property
    def account(self) -> str:
        return "es-deployer" + "@" + f"{self.project}.iam.gserviceaccount.com"

    @staticmethod
    def handles(argv: list[str]) -> bool:
        keys = ["gcloud", "compute", "os-login", "ssh-keys"]
        return (
            argv[:1] in (["ssh-keygen"], ["ssh"])
            or argv[:3] == [*keys[:2], "ssh"]
            or argv[:5] in ([*keys, "add"], [*keys, "remove"])
        )

    def run(self, argv: list[str], remote: Callable[[str], str]) -> str:
        """Answer ``argv``; a login runs the command after ``--`` through ``remote``."""
        if argv[:3] == ["gcloud", "compute", "ssh"]:
            raise self.fail(f"ERROR: (gcloud.compute.ssh) Could not fetch resource: - {PROJECTS_GET}", "")
        if argv[0] == "ssh-keygen":
            return self._keygen(argv)
        if argv[4] == "add":
            return self._add(argv)
        if argv[4] == "remove":
            return self._remove(argv)
        return self._ssh(argv, remote)

    def _keygen(self, argv: list[str]) -> str:
        assert argv[:-2] == ["ssh-keygen", "-t", "ed25519", "-N", "", "-q", "-C", "es-deploy"] and argv[-2] == "-f"
        key = Path(argv[-1])
        n = len(self.generated)
        key.write_text(f"{PRIVATE} {n}\n", encoding="utf-8")  # not a PEM block: the public lint refuses those
        Path(f"{key}.pub").write_text(f"ssh-ed25519 AAAAfake{n} es-deploy\n", encoding="utf-8")
        self.generated.append(key)
        return ""

    def _public(self, argv: list[str], verb: str) -> str:
        path = _value(argv, "--key-file")
        if path is None:
            raise self.fail(f"gcloud compute os-login ssh-keys {verb}: exit 2: one of --key or --key-file", "")
        text = Path(path).read_text(encoding="utf-8")
        assert not text.startswith(PRIVATE), f"ssh-keys {verb} was given the private key {path} (an I-8 breach)"
        if _value(argv, "--account") != self.account or _value(argv, "--project") != self.project:
            # No account: gcloud takes the OS Login user from core/account, which the federation step leaves unset.
            raise self.fail(f"gcloud compute os-login ssh-keys {verb}: exit 1: You do not currently have an active "
                            "account selected.", "")  # fmt: skip
        return text.strip()

    def _add(self, argv: list[str]) -> str:
        public = self._public(argv, "add")
        assert _value(argv, "--format") == "json"
        ttl = _value(argv, "--ttl")
        match = TTL.fullmatch(ttl or "")
        if ttl is not None and match is None:
            raise self.fail("gcloud compute os-login ssh-keys add: exit 2: invalid --ttl", "")
        minutes = int(match.group(1)) * MINUTES[match.group(2)] if match else None
        self.profile[public] = minutes or None  # --ttl 0, or no --ttl: the key never expires
        if self.answer is not None:
            return self.answer
        accounts = self.posix_accounts
        if accounts is None:
            accounts = [{"primary": True, "username": self.username, "uid": "1001", "gid": "1001",
                         "homeDirectory": f"/home/{self.username}", "operatingSystemType": "LINUX"}]  # fmt: skip
        profile = {"name": self.account, "posixAccounts": accounts, "sshPublicKeys": {"fp": {"key": public}}}
        if accounts == []:
            del profile["posixAccounts"]  # gcloud's JSON leaves out an empty repeated field
        return json.dumps({"loginProfile": profile})

    def _remove(self, argv: list[str]) -> str:
        public = self._public(argv, "remove")
        if public not in self.profile:
            raise self.fail("gcloud compute os-login ssh-keys remove: exit 1: Cannot find requested SSH key.", "")
        del self.profile[public]
        self.removed.append(public)
        return ""

    def _refuse(self, why: str, user: str = "") -> BaseException:
        """OpenSSH's refusal; it names the user (``<user>@es-vm: Permission denied …``), as the real one does."""
        self.refused.append(why)
        return self.fail(f"ssh -n -F none: exit 255: {user + '@es-vm: ' if user else ''}{why}", "")

    def _ssh(self, argv: list[str], remote: Callable[[str], str]) -> str:
        options = _options(argv)
        proxy = options.get("ProxyCommand", "")
        if not proxy.startswith("gcloud compute start-iap-tunnel es-vm 22 --listen-on-stdin"):
            raise self._refuse("ssh: connect to host es-vm port 22: no route (no IAP ProxyCommand)")
        assert f"--zone={self.zone}" in proxy.split() and f"--project={self.project}" in proxy.split()
        key = _value(argv, "-i")
        public = Path(f"{key}.pub").read_text(encoding="utf-8").strip() if key and Path(f"{key}.pub").is_file() else ""
        dash = argv.index("--")
        user = argv[dash - 1].split("@", 1)[0]
        if key is None or Path(key) not in self.generated or public not in self.profile or self.guest_refuses:
            raise self._refuse("Permission denied (publickey).", user)  # the guest's OS Login lookup finds no such key
        if user != self.username:
            raise self._refuse("Permission denied (publickey).", user)  # the key belongs to another POSIX user
        known = options.get("UserKnownHostsFile")
        if known and options.get("StrictHostKeyChecking") == "accept-new" and not Path(known).exists():
            Path(known).write_text("es-vm ssh-ed25519 AAAAhost\n", encoding="utf-8")  # trust on first use
        self.logins.append(argv)
        return remote(" ".join(argv[dash + 1 :]))
