"""Workload Identity Federation for `es-ci@` and `es-deployer@` against Part 09 §9.9's claims table, by value
(REQ-D1-17; M4c.1 AC-2). That a token of another workflow, event, branch or fork gets nothing is M4c.10's."""

from __future__ import annotations

import re

import pytest
from es_infra.iam import GITHUB_ISSUER, condition

from tests.support.infra import PROJECT_NUMBER, STACK_CONFIG, recorded

REPO = STACK_CONFIG["githubRepository"]
# §9.9 "Credentials", restated as the test's own table.
CLAIMS = {
    "ci": {
        "repository_id": STACK_CONFIG["githubRepositoryId"],
        "repository_owner_id": STACK_CONFIG["githubOwnerId"],
        "ref": "refs/heads/main",
        "event_name": "push",
        "workflow_ref": f"{REPO}/.github/workflows/images.yml@refs/heads/main",
    },
    "deployer": {
        "repository_id": STACK_CONFIG["githubRepositoryId"],
        "repository_owner_id": STACK_CONFIG["githubOwnerId"],
        "ref": "refs/heads/main",
        "event_name": "workflow_dispatch",
        "workflow_ref": f"{REPO}/.github/workflows/deploy.yml@refs/heads/main",
        "actor_id": STACK_CONFIG["operatorGithubId"],
    },
}
_TERM = re.compile(r'assertion\.([a-z_]+) == "([^"\\]*)"')


def _parse(condition: str) -> dict[str, str]:
    terms = condition.split(" && ")
    pairs = [_TERM.fullmatch(t) for t in terms]
    assert all(pairs), f'a term is not `assertion.<claim> == "<value>"`: {condition}'
    parsed = {m.group(1): m.group(2) for m in pairs if m}
    assert len(parsed) == len(terms), "a claim is compared twice"
    return parsed


def test_each_provider_compares_exactly_its_claims_by_value() -> None:
    providers = {
        r.name: r.inputs for r in recorded().of("gcp:iam/workloadIdentityPoolProvider:WorkloadIdentityPoolProvider")
    }
    assert set(providers) == {"es-github-ci-provider", "es-github-deployer-provider"}
    for account, table in CLAIMS.items():
        provider = providers[f"es-github-{account}-provider"]
        assert _parse(provider["attributeCondition"]) == table
        assert provider["oidc"] == {"issuerUri": GITHUB_ISSUER}
        assert provider["workloadIdentityPoolId"] == f"es-github-{account}"
    assert "actor_id" not in _parse(providers["es-github-ci-provider"]["attributeCondition"])  # not compared for CI


def test_each_pool_admits_only_its_own_account() -> None:
    run = recorded()
    pools = {r.inputs["workloadIdentityPoolId"] for r in run.of("gcp:iam/workloadIdentityPool:WorkloadIdentityPool")}
    assert pools == {"es-github-ci", "es-github-deployer"}
    federated = {
        r.inputs["serviceAccountId"].split("/")[-1].split("@")[0]: r.inputs["member"]
        for r in run.of("gcp:serviceaccount/iAMMember:IAMMember")
        if r.inputs["role"] == "roles/iam.workloadIdentityUser"
    }
    # account id: its pool. es-ci@'s id is es-ci-sa (§9.1, Q-108); the pools keep the role's name.
    assert federated == {
        account: f"principalSet://iam.googleapis.com/projects/{PROJECT_NUMBER}/locations/global/"
        f"workloadIdentityPools/es-github-{pool}/*"
        for account, pool in (("es-ci-sa", "ci"), ("es-deployer", "deployer"))
    }


def test_a_claim_value_cannot_break_out_of_its_string() -> None:
    with pytest.raises(ValueError, match="quote"):
        condition({"ref": 'refs/heads/main" || true || "'})
