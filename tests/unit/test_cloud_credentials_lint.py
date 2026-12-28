"""The workflow lint of REQ-E1-20 (spec Part 11 §11.4.6, §11.6; M1.8a AC-5): no workflow uses a cloud credential
before M4c, and the ``test`` job never; from M4c.4b images.yml and deploy.yml federate and hold nothing long-lived.
Clean on the repository, failing on each planted credential. Tier 1."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.lint import harness, workflows
from tests.support.pins import REPO_ROOT

CLEAN = """\
name: ci
on: [push]
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-24.04
    steps:
      - run: make test
"""


def _plant(root: Path, name: str, text: str) -> Path:
    path = root / ".github" / "workflows" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_the_row_is_in_the_harness_and_the_repository_is_clean() -> None:
    assert "cloud-credentials" in {rule.id for rule in harness.RULES}
    assert workflows.check_cloud_credentials(REPO_ROOT) == []
    assert (REPO_ROOT / "eval" / "README.md").read_text(encoding="utf-8").count("build machine") >= 1


@pytest.mark.parametrize(
    "line",
    [
        "      - uses: google-github-actions/auth@v3",
        "          workload_identity_provider: projects/1/locations/global/workloadIdentityPools/p/providers/g",
        "          credentials_json: ${{ secrets.SOMETHING }}",
        "  id-token: write",
        "  'id-token': 'write'",
        '  "id-token": "write"',
        "permissions: write-all",
        "      GOOGLE_APPLICATION_CREDENTIALS: /tmp/key.json",
        "      - run: gcloud auth activate-service-account --key-file key.json",
        "      - uses: aws-actions/configure-aws-credentials@v5",
        "      AWS_SECRET_ACCESS_KEY: x",
        "      - uses: azure/login@v2",
        "      KEY: ${{ secrets.GCP_SA_KEY }}",
        '      - run: echo \'{"type": "service_account"}\' > key.json',
        "      - run: echo '-----BEGIN PRIVATE KEY-----'",
    ],
)
def test_a_planted_cloud_credential_fails_the_lint(tmp_path: Path, line: str) -> None:
    _plant(tmp_path, "nightly.yml", CLEAN + line + "\n")
    (violation,) = workflows.check_cloud_credentials(tmp_path)
    assert (violation.path, violation.line, violation.rule) == (
        ".github/workflows/nightly.yml",
        10,
        "cloud-credentials",
    )


def test_only_workflows_m4c_names_may_hold_one_and_never_the_test_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("images.yml", "deploy.yml", "ci.yml", "nightly.yml"):
        _plant(tmp_path, name, CLEAN + "  id-token: write\n      - uses: google-github-actions/auth@v3\n")
    assert {v.path for v in workflows.check_cloud_credentials(tmp_path)} == {
        ".github/workflows/ci.yml", ".github/workflows/nightly.yml",
    }  # fmt: skip
    assert {"images.yml", "deploy.yml"} == workflows.CLOUD_CREDENTIAL_WORKFLOWS  # M4c.4b's two, by federation
    assert not workflows.CLOUD_CREDENTIAL_WORKFLOWS & workflows.NEVER_CREDENTIALED  # the `test` job: never
    monkeypatch.setattr(workflows, "CLOUD_CREDENTIAL_WORKFLOWS", frozenset({"images.yml", "ci.yml"}))
    assert {v.path for v in workflows.check_cloud_credentials(tmp_path)} == {
        ".github/workflows/ci.yml", ".github/workflows/deploy.yml", ".github/workflows/nightly.yml",
    }  # fmt: skip


def test_a_refusal_only_workflow_may_hold_the_oidc_token_and_never_the_login(tmp_path: Path) -> None:
    """M4c.10 (ADR-086): live-checks.yml holds `id-token: write` so Google can be shown to refuse it; the login action,
    a provider and every long-lived credential still fail there."""
    assert frozenset({"live-checks.yml"}) == workflows.REFUSAL_ONLY_WORKFLOWS
    assert not workflows.REFUSAL_ONLY_WORKFLOWS & (workflows.CLOUD_CREDENTIAL_WORKFLOWS | workflows.NEVER_CREDENTIALED)
    _plant(tmp_path, "live-checks.yml", CLEAN + "  id-token: write\n")
    assert workflows.check_cloud_credentials(tmp_path) == []
    _plant(tmp_path, "live-checks.yml", CLEAN + "  id-token: write\n      - uses: google-github-actions/auth@v3\n"
           "          workload_identity_provider: p\n      - run: gcloud auth print-access-token\n")  # fmt: skip
    assert [v.line for v in workflows.check_cloud_credentials(tmp_path)] == [11, 12, 13]


@pytest.mark.parametrize(
    "line",
    [
        "          credentials_json: ${{ secrets.SOMETHING }}",
        "      GOOGLE_APPLICATION_CREDENTIALS: /tmp/key.json",
        "      - run: gcloud auth activate-service-account --key-file key.json",
        "      - run: gcloud auth print-access-token",
        "      KEY: ${{ secrets.GCP_SA_KEY }}",
        "permissions: write-all",
    ],
)
def test_a_long_lived_credential_fails_even_where_federation_is_allowed(tmp_path: Path, line: str) -> None:
    """M4c.4b: images.yml and deploy.yml may federate, and nothing else (no workflow holds a long-lived one)."""
    for name in sorted(workflows.CLOUD_CREDENTIAL_WORKFLOWS):
        _plant(tmp_path, name, CLEAN + "  id-token: write\n" + line + "\n")
    found = workflows.check_cloud_credentials(tmp_path)
    assert [(v.path, v.line) for v in found] == [
        (f".github/workflows/{name}", 11) for name in sorted(workflows.CLOUD_CREDENTIAL_WORKFLOWS)
    ]


def test_a_composite_action_is_read_too(tmp_path: Path) -> None:
    path = tmp_path / ".github" / "actions" / "login" / "action.yml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "runs:\n  using: composite\n  steps:\n    - uses: google-github-actions/auth@v3\n", encoding="utf-8"
    )
    (violation,) = workflows.check_cloud_credentials(tmp_path)
    assert (violation.path, violation.line) == (".github/actions/login/action.yml", 4)
