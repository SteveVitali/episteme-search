"""The Secret Manager secrets under Pulumi mocks (Part 09 §9.8; REQ-D1-01): created empty, in the region, one per
secret of the shared path table."""

from __future__ import annotations

from es.config.secrets import SECRET_FILES
from tests.support.infra import recorded


def test_the_secrets_are_the_path_tables_and_hold_no_version() -> None:
    run = recorded()
    secrets = {r.inputs["secretId"]: r.inputs for r in run.of("gcp:secretmanager/secret:Secret")}
    # §9.8's five, and es-legal (ADR-070 decision 1): exactly the secrets the in-process reader maps files from.
    assert set(secrets) == {f.secret for f in SECRET_FILES.values()}
    assert {"es-anthropic", "es-voyage", "es-github-oauth", "es-app-keys", "es-db"} < set(secrets)
    for secret in secrets.values():
        assert secret["replication"] == {"userManaged": {"replicas": [{"location": "us-central1"}]}}
    assert not [r for r in run if r.type.startswith("gcp:secretmanager/secretVersion")]  # values are HUMAN-H11's
