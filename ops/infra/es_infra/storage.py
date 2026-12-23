"""The buckets, the ``es`` image repository and the Secret Manager secrets (Part 09 §9.1, §9.8, §9.9, §9.10;
Part 10 §10.6)."""

from __future__ import annotations

from dataclasses import dataclass

import pulumi_gcp as gcp

from es_infra.base import Ctx

__all__ = ["EVAL_TEXT_DAYS", "SECRETS", "Storage", "storage"]

# §9.8's five secrets, plus `es-legal`, the sixth row of the shared path table (`es.config.secrets.SECRET_FILES`;
# ADR-070 decision 1; ADR-071 decision 6). Created empty: values are HUMAN-H11's and never reach code or state.
SECRETS = ("es-anthropic", "es-voyage", "es-github-oauth", "es-app-keys", "es-db", "es-legal")
EVAL_TEXT_DAYS = 97  # Part 10 §10.6, Q-57: article text, 97 days per copy from fetch
_DAY_S = 86_400


@dataclass(frozen=True)
class Storage:
    backup: gcp.storage.Bucket
    control: gcp.storage.Bucket
    evaluation: gcp.storage.Bucket
    source: gcp.storage.Bucket
    repository: gcp.artifactregistry.Repository
    secrets: dict[str, gcp.secretmanager.Secret]


def _bucket(ctx: Ctx, role: str, rules: list[gcp.storage.BucketLifecycleRuleArgs]) -> gcp.storage.Bucket:
    """Regional, Standard, uniform access, public access prevented, no soft delete and no versions: a deleted or
    aged-out object is gone, so a lifecycle bound is the bound (§9.10; Part 10 §10.6)."""
    name = ctx.settings.bucket(role)
    return gcp.storage.Bucket(
        name,
        name=name,
        project=ctx.settings.project,
        location=ctx.settings.region.upper(),
        storage_class="STANDARD",
        uniform_bucket_level_access=True,
        public_access_prevention="enforced",
        soft_delete_policy=gcp.storage.BucketSoftDeletePolicyArgs(retention_duration_seconds=0),
        versioning=gcp.storage.BucketVersioningArgs(enabled=False),
        lifecycle_rules=rules,
        force_destroy=False,
        opts=ctx.opts(protect=True),
    )


def _delete_at(age_days: int, prefixes: list[str] | None = None) -> gcp.storage.BucketLifecycleRuleArgs:
    return gcp.storage.BucketLifecycleRuleArgs(
        action=gcp.storage.BucketLifecycleRuleActionArgs(type="Delete"),
        condition=gcp.storage.BucketLifecycleRuleConditionArgs(age=age_days, matches_prefixes=prefixes),
    )


def storage(ctx: Ctx) -> Storage:
    s = ctx.settings
    # 2 days for hourly user-state copies, 13 for everything (a day of margin under 14: lifecycle is asynchronous).
    backup = _bucket(ctx, "backup", [_delete_at(2, ["userstate/hourly/"]), _delete_at(13)])
    control = _bucket(ctx, "control", [])  # one object the capper replaces, `control/gcp-budget.json` (§9.2)
    evaluation = _bucket(ctx, "eval", [_delete_at(EVAL_TEXT_DAYS, ["text/"])])  # created at M4c.1 (§9.1)
    source = _bucket(ctx, "source", [])  # es-capper's source archive, which its build reads (M4c.2; ADR-072)
    repository = gcp.artifactregistry.Repository(
        "es-repository",
        project=s.project,
        location=s.region,
        repository_id="es",
        format="DOCKER",
        cleanup_policy_dry_run=False,
        # §9.9: the 10 newest and every tagged image stay (the only DELETE rule matches untagged images; the
        # `applied-*` tags of the last five releases are also kept by name); untagged images go at 30 days.
        cleanup_policies=[
            gcp.artifactregistry.RepositoryCleanupPolicyArgs(
                id="keep-newest-10",
                action="KEEP",
                most_recent_versions=gcp.artifactregistry.RepositoryCleanupPolicyMostRecentVersionsArgs(keep_count=10),
            ),
            gcp.artifactregistry.RepositoryCleanupPolicyArgs(
                id="keep-tagged",
                action="KEEP",
                condition=gcp.artifactregistry.RepositoryCleanupPolicyConditionArgs(
                    tag_state="TAGGED",
                    tag_prefixes=["applied-"],  # the last five applied releases (§9.9 step 4)
                ),
            ),
            gcp.artifactregistry.RepositoryCleanupPolicyArgs(
                id="delete-untagged-30d",
                action="DELETE",
                condition=gcp.artifactregistry.RepositoryCleanupPolicyConditionArgs(
                    tag_state="UNTAGGED", older_than=f"{30 * _DAY_S}s"
                ),
            ),
        ],
        opts=ctx.opts(),
    )
    secrets = {
        name: gcp.secretmanager.Secret(
            name,
            project=s.project,
            secret_id=name,
            replication=gcp.secretmanager.SecretReplicationArgs(
                user_managed=gcp.secretmanager.SecretReplicationUserManagedArgs(
                    replicas=[gcp.secretmanager.SecretReplicationUserManagedReplicaArgs(location=s.region)]
                )
            ),
            opts=ctx.opts(),
        )
        for name in SECRETS
    }  # no SecretVersion: the program creates the secrets empty (§9.1 "IaC"; §9.8 "Delivery")
    return Storage(backup, control, evaluation, source, repository, secrets)
