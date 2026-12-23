"""The app image content test (REQ-E1-02; spec §11.3): none of eval/, tests/ or ops/infra/ is in the image."""

from __future__ import annotations

import hashlib
import json
import subprocess
from functools import cache
from typing import Any

import pytest

from tests.support.pins import REPO_ROOT

pytestmark = pytest.mark.image

# Runs inside the image, with no network: lists /app and searches the whole file system for the excluded trees.
PROBE = r"""
import json, os, sys
found = {"app": sorted(os.listdir("/app")), "ops_infra": os.path.exists("/app/ops/infra"), "es_eval": [],
         "pulumi_yaml": [], "uid": os.getuid()}
for top in ("/app", sys.prefix, "/usr/local/lib", "/opt"):
    for root, dirs, files in os.walk(top):
        if "es_eval" in dirs:
            found["es_eval"].append(os.path.join(root, "es_eval"))
        if "Pulumi.yaml" in files:
            found["pulumi_yaml"].append(os.path.join(root, "Pulumi.yaml"))
# The evaluation SDK as files, importable or not: its package directory and installed metadata (M0.9). Google's SDK is
# in no dependency set (Q-104); the probe keeps looking for it all the same.
found["sdk_files"] = []
for top in sys.path:
    if not os.path.isdir(top):
        continue
    for entry in os.listdir(top):
        lowered = entry.lower()
        if lowered == "openai" or lowered.startswith(("openai-", "google_genai-")):
            found["sdk_files"].append(os.path.join(top, entry))
    if os.path.isdir(os.path.join(top, "google", "genai")):
        found["sdk_files"].append(os.path.join(top, "google", "genai"))
for name in ("es_eval", "openai", "google.genai"):
    try:
        __import__(name)
        found.setdefault("importable", []).append(name)
    except ImportError:
        pass
print(json.dumps(found))
"""


@cache
def probe(image: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python", image, "-c", PROBE],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return json.loads(proc.stdout)  # type: ignore[no-any-return]


def test_app_holds_the_product_and_nothing_excluded(app_image: str) -> None:
    found = probe(app_image)
    assert "es" in found["app"]  # the probe looked at a real app tree
    assert "config" in found["app"]  # the files es/config reads (M0.2)
    assert "legal" in found["app"]  # the texts /legal renders (Part 08 §8.10; M4b.4)
    # §11.3 excludes eval/, tests/ and ops/infra/; §9.9 later adds ops/vm/ and the release files, so ops/ may exist.
    assert not {"eval", "tests"} & set(found["app"]), found["app"]
    assert found["ops_infra"] is False


def test_no_evaluation_package_or_infra_program_anywhere(app_image: str) -> None:
    found = probe(app_image)
    assert found["es_eval"] == []
    assert found["pulumi_yaml"] == []


def test_evaluation_sdks_are_not_importable(app_image: str) -> None:
    assert probe(app_image).get("importable", []) == []


def test_evaluation_sdks_are_not_installed(app_image: str) -> None:
    """REQ-D3-08, REQ-F3-17: neither SDK's package nor its distribution metadata is anywhere on the image's path."""
    assert probe(app_image)["sdk_files"] == []


def test_app_runs_as_a_non_root_user(app_image: str) -> None:
    assert probe(app_image)["uid"] != 0


def test_the_registry_versions_ship_and_parse_offline(app_image: str) -> None:
    """The loader reads data/registry/ inside the image (M0.4; §11.3), and the suffix-list snapshot needs no network."""
    script = (
        "from es.registry.data import read_registry; from es.registry.hosts import HostMatcher, psl_snapshot_version; "
        "v2 = read_registry(2); m = HostMatcher(v2.by_domain()); "
        "print(len(v2.rows), len(v2.in_scope_domains), m.match('www.marketbeat.com').domain, "
        "psl_snapshot_version().startswith('tldextract-'))"
    )
    proc = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python", app_image, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert proc.stdout.split() == ["440", "426", "marketbeat.com", "True"]


# The release's files outside containers (Part 09 §9.9 "Release contents"; M4c.4b; D-M4c.1-1's release half): what
# es-deploy copies to /opt/es/releases/<git_sha>/ — /app/release/ (compose.prod.yaml, the Caddyfile, ops/vm/) with es/
# and config/ — is this tree's, byte for byte, and holds no other part of ops/.
RELEASE_PROBE = r"""
import hashlib, json, os
out = {}
for top in ("/app/release", "/app/es", "/app/config"):
    for root, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            path = os.path.join(root, name)
            out[path] = hashlib.sha256(open(path, "rb").read()).hexdigest()
print(json.dumps(out))
"""


def test_the_image_carries_the_release_files_and_nothing_else_of_ops(app_image: str) -> None:
    proc = subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "python", app_image, "-c",
                           RELEASE_PROBE], capture_output=True, text=True, check=True, timeout=120)  # fmt: skip
    found: dict[str, str] = json.loads(proc.stdout)
    expected = {"/app/release/compose.prod.yaml": REPO_ROOT / "compose.prod.yaml",
                "/app/release/ops/Caddyfile": REPO_ROOT / "ops/Caddyfile"}  # fmt: skip
    for path in sorted((REPO_ROOT / "ops/vm").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            expected[f"/app/release/{path.relative_to(REPO_ROOT).as_posix()}"] = path
    for name in ("__init__.py", "clock.py"):  # D-M4c.1-1: the host tools' clock, from the release (ADR-071)
        expected[f"/app/es/{name}"] = REPO_ROOT / "es" / name
    expected["/app/config/edge.toml"] = REPO_ROOT / "config/edge.toml"
    for image_path, source in expected.items():
        assert found.get(image_path) == hashlib.sha256(source.read_bytes()).hexdigest(), image_path
    release = {p for p in found if p.startswith("/app/release/")}
    assert release == {p for p in expected if p.startswith("/app/release/")}  # no ops/infra, ops/ci or ops/capper
