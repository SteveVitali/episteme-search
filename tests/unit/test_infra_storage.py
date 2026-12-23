"""The buckets and the snapshot schedule under Pulumi mocks (Part 09 §9.1, §9.10; Part 10 §10.6; REQ-D1-21,
REQ-D1-01; the late clauses REQ-D3-02 (the evaluation bucket's 97 days) and REQ-B2-29 (backups gone within 14 days)).

``_deleted_at`` evaluates a bucket's lifecycle rules the way Cloud Storage does for an object of a given name and
age (an object matches a Delete rule when every condition holds; any matching rule deletes it), so the age bounds
are read from what the program declares, not restated."""

from __future__ import annotations

from typing import Any

import pytest
from es_infra.compute import SNAPSHOT_RECYCLE_DAYS, SNAPSHOT_RETENTION_DAYS

from tests.support.infra import recorded

PREFIX = "es-mock-project-es-"


def _bucket(role: str) -> dict[str, Any]:
    return recorded().one("gcp:storage/bucket:Bucket", PREFIX + role).inputs


def _deleted_at(bucket: dict[str, Any], name: str, horizon: int = 400) -> int | None:
    """The first age in days at which a lifecycle rule deletes ``name`` (None: never, within the horizon)."""
    for age in range(horizon + 1):
        for rule in bucket.get("lifecycleRules", []):
            cond = rule["condition"]
            if rule["action"]["type"] != "Delete" or age < cond.get("age", 0):
                continue
            if any(name.startswith(p) for p in cond.get("matchesPrefixes", [""])):
                return age
    return None


@pytest.mark.parametrize("role", ["backup", "control", "eval", "source"])
def test_every_bucket_is_regional_uniform_private_and_keeps_no_deleted_copy(role: str) -> None:
    b = _bucket(role)
    assert (b["location"], b["storageClass"]) == ("US-CENTRAL1", "STANDARD")
    assert b["uniformBucketLevelAccess"] is True
    assert b["publicAccessPrevention"] == "enforced"
    assert b["softDeletePolicy"] == {"retentionDurationSeconds": 0}
    assert b["versioning"] == {"enabled": False}
    assert b["forceDestroy"] is False


def test_the_backup_lifecycle_is_2_days_for_hourly_copies_and_13_for_the_rest() -> None:
    backup = _bucket("backup")
    assert _deleted_at(backup, "userstate/hourly/2026-12-22T10.dump") == 2
    for name in ("userstate/daily/2026-12-22.dump", "userstate/manifests/2026-12-22T10.json", "safety/x.json"):
        assert _deleted_at(backup, name) == 13


def test_no_backup_or_user_state_copy_outlives_14_days() -> None:
    """REQ-B2-29's "backups age out within 14 days" (D-M4b.2-1): bucket copies by their lifecycle, snapshots by
    their retention and the recycle bin."""
    backup = _bucket("backup")
    for name in ("userstate/hourly/a", "userstate/daily/a", "userstate/manifests/a", "safety/a", "anything"):
        age = _deleted_at(backup, name)
        assert age is not None and age <= 14
    policy = recorded().one("gcp:compute/resourcePolicy:ResourcePolicy", "es-data-4h").inputs
    retention = policy["snapshotSchedulePolicy"]["retentionPolicy"]["maxRetentionDays"]
    (recycle,) = recorded().of("gcp:compute/snapshotRecycleBinPolicy:SnapshotRecycleBinPolicy")
    (rule,) = recycle.inputs["rules"]
    assert rule["name"] == "default"
    bin_days = rule["standardSnapshots"]["retentionDurationDays"]
    assert (retention, bin_days) == (SNAPSHOT_RETENTION_DAYS, SNAPSHOT_RECYCLE_DAYS) == (11, 3)
    assert retention + bin_days <= 14


def test_the_evaluation_bucket_deletes_text_at_97_days_and_nothing_else() -> None:
    """REQ-D3-02's bucket lifecycle (§10.6; Q-57): an object under ``text/`` goes at 97 days from its creation."""
    evaluation = _bucket("eval")
    (rule,) = evaluation["lifecycleRules"]
    assert rule == {"action": {"type": "Delete"}, "condition": {"age": 97, "matchesPrefixes": ["text/"]}}
    assert _deleted_at(evaluation, "text/s1/doc-1.json") == 97
    assert _deleted_at(evaluation, "vectors/s1/part-0001.npy") is None
    assert _deleted_at(_bucket("control"), "control/gcp-budget.json") is None


def test_the_snapshot_schedule_is_every_4h_from_midnight_regional_and_attached_to_es_data() -> None:
    run = recorded()
    policy = run.one("gcp:compute/resourcePolicy:ResourcePolicy", "es-data-4h").inputs
    schedule = policy["snapshotSchedulePolicy"]
    assert schedule["schedule"] == {"hourlySchedule": {"hoursInCycle": 4, "startTime": "00:00"}}
    assert schedule["retentionPolicy"]["onSourceDiskDelete"] == "APPLY_RETENTION_POLICY"
    assert schedule["snapshotProperties"]["storageLocations"] == "us-central1"
    (attachment,) = run.of("gcp:compute/diskResourcePolicyAttachment:DiskResourcePolicyAttachment")
    assert (attachment.inputs["disk"], attachment.inputs["name"]) == ("es-data", "es-data-4h")
    assert len(run.of("gcp:compute/resourcePolicy:ResourcePolicy")) == 1
