"""The proxy's certificate store is in no snapshot source, bucket upload, image or secret list (spec Part 09 §9.3
"Storage"; REQ-F1-03; I-8's neighbours). The serial across a deploy, a reload and a reboot is M4c.10's (§11.1).

The store is ``/var/lib/es/caddy`` on the boot disk, mounted at the proxy's ``/data`` (compose.prod.yaml). The one
snapshot target is es-data (``/srv``); the images are built from allow-lists that hold no host state and the proxy
runs the official image unmodified; the secret path table is ``/run/es/secrets``; and the two uploaders (safety records,
user-state copies) send database rows, never a file of the host. A file that names the store outside the few that
own it fails here.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import PurePosixPath

from es_host import secrets as host_secrets
from es_infra.compute import DATA_DEVICE

from es.config.secrets import SECRET_FILES
from tests.support.infra import recorded
from tests.support.pins import REPO_ROOT

STORE = PurePosixPath("/var/lib/es/caddy")
# The files that may name the store: where it is mounted, made, read by the certificate row, and documented; RB-6's
# TLS-key step empties it so the proxy issues again (M4c.6).
OWNERS = {
    "compose.prod.yaml", "ops/vm/install.sh", "ops/vm/tmpfiles/es.conf", "ops/vm/lib/es_host/ops_check.py",
    "ops/runbook/RB-06.md", "tests/unit/test_certificate_path.py", "tests/unit/test_compose.py",
    "tests/unit/test_edge_alerts.py", "tests/unit/test_vm_install.py",
}  # fmt: skip


def test_the_one_snapshot_target_is_es_data_at_srv_and_the_store_is_not_under_it() -> None:
    run = recorded()
    attachments = run.of("gcp:compute/diskResourcePolicyAttachment:DiskResourcePolicyAttachment")
    assert [a.inputs["disk"] for a in attachments] == [DATA_DEVICE]
    install = (REPO_ROOT / "ops/vm/install.sh").read_text(encoding="utf-8")
    assert re.search(r'echo "UUID=\$uuid /srv ext4 ', install)  # es-data is mounted at /srv, and only there
    assert not STORE.is_relative_to("/srv")


def test_no_image_carries_host_state_and_the_proxy_image_is_the_official_one() -> None:
    for dockerfile in ("Dockerfile", "docker/db/Dockerfile"):
        text = (REPO_ROOT / dockerfile).read_text(encoding="utf-8")
        # M4c.4b: the app image carries the release's Caddyfile and ops/vm/ as files under /app/release (Part 09 §9.9
        # "Release contents"), never the store or any host state.
        code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
        caddy = [line for line in code if "caddy" in line.lower()]
        assert caddy == (["COPY ops/Caddyfile /app/release/ops/Caddyfile"] if dockerfile == "Dockerfile" else [])
        assert "/var/lib/es" not in text, dockerfile
    ignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    opened = [line for line in ignore.splitlines() if line.startswith("!") and ("ops" in line or "var" in line)]
    assert opened == ["!ops/Caddyfile", "!ops/vm/"]  # the release's files; nothing under var/, no other ops/
    proxy = re.search(r"(?ms)^  proxy:\n(.*?)\n\n", (REPO_ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))
    assert proxy and "build:" not in proxy.group(1) and re.search(r"image: caddy:\S+@sha256:", proxy.group(1))


def test_the_secret_path_table_holds_no_certificate_path() -> None:
    """The host writes every secret under /run/es/secrets/<service>/ (a tmpfs) and the containers read /run/secrets;
    neither is the store, and no secret's name is a certificate or key of it."""
    root = PurePosixPath(str(host_secrets.RUN_DIR))
    assert not root.is_relative_to(STORE) and not STORE.is_relative_to(root)
    assert not any(name.endswith((".crt", ".key", ".pem")) for name in (*SECRET_FILES, *host_secrets.HOST_FILES))


def test_only_the_owning_files_name_the_store() -> None:
    """No uploader, snapshot list or image recipe names it: a new reference has to be added here, with its reason."""
    tracked = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=REPO_ROOT, capture_output=True,
                             text=True, check=True).stdout.split()  # fmt: skip
    skip = ("docs/",)  # the spec, the ledgers and the ADRs describe it
    naming = set()
    for rel in tracked:
        path = REPO_ROOT / rel
        if rel.startswith(skip) or not path.is_file():
            continue
        try:
            if str(STORE) in path.read_text(encoding="utf-8"):
                naming.add(rel)
        except UnicodeDecodeError:
            continue
    assert naming == OWNERS
