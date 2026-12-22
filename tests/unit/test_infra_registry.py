"""The `es` repository's cleanup policy under Pulumi mocks (Part 09 §9.9 "Build"; REQ-D1-18; M4c.1 AC-3)."""

from __future__ import annotations

from datetime import timedelta

from tests.support.infra import recorded


def test_one_docker_repository_named_es_in_the_region() -> None:
    (repo,) = recorded().of("gcp:artifactregistry/repository:Repository")
    assert (repo.inputs["repositoryId"], repo.inputs["format"], repo.inputs["location"]) == (
        "es",
        "DOCKER",
        "us-central1",
    )
    assert repo.inputs["cleanupPolicyDryRun"] is False


def test_cleanup_keeps_ten_and_every_tagged_image_and_deletes_only_untagged_after_30_days() -> None:
    (repo,) = recorded().of("gcp:artifactregistry/repository:Repository")
    policies = {p["id"]: p for p in repo.inputs["cleanupPolicies"]}
    keep = [p for p in policies.values() if p["action"] == "KEEP"]
    delete = [p for p in policies.values() if p["action"] == "DELETE"]
    assert {"mostRecentVersions": {"keepCount": 10}} in [{k: v for k, v in p.items() if k == "mostRecentVersions"}
                                                         for p in keep]  # fmt: skip
    assert any(p.get("condition") == {"tagState": "TAGGED", "tagPrefixes": ["applied-"]} for p in keep)
    (only_delete,) = delete
    assert only_delete["condition"]["tagState"] == "UNTAGGED"  # no DELETE rule can match a tagged version
    assert "tagPrefixes" not in only_delete["condition"] and "packageNamePrefixes" not in only_delete["condition"]
    assert only_delete["condition"]["olderThan"] == f"{int(timedelta(days=30).total_seconds())}s"
