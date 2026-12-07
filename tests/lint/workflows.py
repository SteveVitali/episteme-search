"""Lint row of M1.8a: no workflow uses a cloud credential before M4c, and the ``test`` job never (a row of the one
harness, ``tests/lint/harness.py``; spec Part 11 §11.4.6, §11.6 "No cloud credential exists in CI before M4c",
REQ-E1-20; I-8).

``cloud-credentials`` reads every workflow under ``.github/workflows/`` and refuses a cloud login action (Google,
AWS, Azure), the OIDC token permission (``id-token: write``, which Workload Identity Federation needs), a cloud
credential variable or secret, a ``gcloud auth`` command, and a service-account key or private key pasted in. It
reads the composite actions under ``.github/actions/`` too, and ``permissions: write-all`` (which grants the token)
counts. S1 and evaluation run on the build machine with the operator's local keys (``eval/README.md``), so no
workflow needs one.

``CLOUD_CREDENTIAL_WORKFLOWS`` names the workflows that may hold one. It is empty until M4c, whose tickets add the
`images` push by Workload Identity Federation and `deploy` (Part 09 §9.9) there; ``ci.yml``, the `test` job, may
never be added.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.lint.harness import Violation

__all__ = ["CLOUD_CREDENTIAL_WORKFLOWS", "NEVER_CREDENTIALED", "check_cloud_credentials"]

CLOUD_CREDENTIAL_WORKFLOWS: frozenset[str] = frozenset()  # M4c adds images.yml and deploy.yml; nothing before
NEVER_CREDENTIALED = frozenset({"ci.yml"})  # the `test` job: none ever (§11.6)

_CREDENTIAL = re.compile(
    r"google-github-actions/auth|workload_identity_provider|credentials_json|service_account_key"
    r"|GOOGLE_APPLICATION_CREDENTIALS|GOOGLE_GHA_CREDS_PATH|CLOUDSDK_AUTH_[A-Z_]+|GOOGLE_CREDENTIALS"
    r"|gcloud\s+auth\s+(activate-service-account|login|print-access-token)"
    r"|aws-actions/configure-aws-credentials|AWS_(ACCESS_KEY_ID|SECRET_ACCESS_KEY|SESSION_TOKEN)|role-to-assume"
    r"|azure/login|AZURE_(CREDENTIALS|CLIENT_SECRET)|ARM_CLIENT_SECRET"
    r"|[\"']?id-token[\"']?\s*:\s*[\"']?write|permissions\s*:\s*[\"']?write-all"
    r"|\"type\"\s*:\s*\"service_account\"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|secrets\.[A-Za-z0-9_]*(GCP|GCLOUD|GOOGLE|AWS|AZURE|SERVICE_ACCOUNT|SA_KEY|WIF|WORKLOAD)[A-Za-z0-9_]*",
    re.IGNORECASE,
)


def _scope(root: Path) -> list[Path]:
    """Every workflow, and every action file under ``.github/actions/`` (a composite action runs inside a job)."""
    workflows = root / ".github" / "workflows"
    actions = root / ".github" / "actions"
    found = sorted(workflows.glob("*.y*ml")) if workflows.is_dir() else []
    return found + (sorted(p for p in actions.rglob("*") if p.is_file()) if actions.is_dir() else [])


def check_cloud_credentials(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in _scope(root):
        exempt = path.parent.name == "workflows" and path.name in CLOUD_CREDENTIAL_WORKFLOWS
        if exempt and path.name not in NEVER_CREDENTIALED:
            continue
        rel = path.relative_to(root).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = _CREDENTIAL.search(line)
            if match:
                found.append(
                    Violation(rel, number, "cloud-credentials",
                              f"{match.group(0)[:40]}: no cloud credential in a workflow before M4c (REQ-E1-20)")
                )  # fmt: skip
    return found
