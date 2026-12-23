"""``ops/Caddyfile`` on the pinned proxy image (spec Part 09 §9.5, §11.6 ``images``: ``caddy validate``; REQ-F1-02).

For each issuer the image adapts the file, the output equals the committed ``tests/fixtures/caddy/adapt-<issuer>.json``
(which the unit lint reads: generated == source), and the lint passes on it. The `images` job runs it
(``pytest -m image tests/images``); locally: ``uv run pytest -m image tests/images/test_caddy_adapt.py``.
"""

from __future__ import annotations

import json
import re
import subprocess

import pytest

from tests.support.loader import load_script
from tests.support.pins import REPO_ROOT

pytestmark = pytest.mark.image

caddy_lint = load_script("ops/ci/caddy_lint.py")
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"


def proxy_image() -> str:
    text = (REPO_ROOT / "compose.prod.yaml").read_text(encoding="utf-8")
    return str(re.findall(r"caddy:\S+@sha256:[0-9a-f]{64}", text)[0])


def caddy(issuer: str, *command: str) -> subprocess.CompletedProcess[str]:
    run = ["docker", "run", "--rm", "--network", "none", "--env", f"ES_TLS_ISSUER={issuer}",
           "--env", f"ES_ACME_DIR={STAGING}", "--volume", f"{REPO_ROOT / 'ops/Caddyfile'}:/etc/caddy/Caddyfile:ro",
           proxy_image(), "caddy", *command, "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]  # fmt: skip
    return subprocess.run(run, capture_output=True, text=True, check=False, timeout=300)


@pytest.mark.parametrize("issuer", ["acme", "internal"])
def test_the_image_adapts_the_caddyfile_to_the_committed_output_and_the_lint_holds(issuer: str) -> None:
    done = caddy(issuer, "adapt")
    assert done.returncode == 0, done.stderr[-2000:]
    config = json.loads(done.stdout)
    committed = json.loads((REPO_ROOT / f"tests/fixtures/caddy/adapt-{issuer}.json").read_text(encoding="utf-8"))
    assert config == committed, "regenerate tests/fixtures/caddy/ from ops/Caddyfile (see the fixture's test)"
    assert caddy_lint.lint(config, issuer, REPO_ROOT, STAGING if issuer == "acme" else None) == []
    validated = caddy(issuer, "validate")
    assert validated.returncode == 0 and "Valid configuration" in validated.stdout + validated.stderr


def test_a_missing_issuer_fails_the_start() -> None:
    done = caddy("", "adapt")
    assert done.returncode != 0 and "tls_" in done.stderr
