"""The identities of Part 09 §9.1 and their grants, and Workload Identity Federation for CI (§9.9 "Credentials").

No service-account key exists anywhere (§9.1 "Identities"; REQ-D1-17): the VM's accounts act through the metadata
server and impersonation, and CI's through federation. `es-capper@`, its roles and its one-object grant are in
`es_infra.capper` (M4c.2).
"""

from __future__ import annotations

from dataclasses import dataclass

import pulumi
import pulumi_gcp as gcp

from es_infra.base import Ctx
from es_infra.compute import Vm
from es_infra.storage import Storage

__all__ = ["CUSTOM_ROLES", "GITHUB_ISSUER", "Accounts", "accounts", "claims", "condition", "grants"]

GITHUB_ISSUER = "https://token.actions.githubusercontent.com"

# Custom roles: the narrowest permission sets §9.1's table allows. `esVmSnapshotSweep` is bound only under a
# condition on the snapshot name (`predeploy-*`; O2, assumed until M4c.10); `esDeployerSnapshots` only on `es-data`
# among the disks, so the boot disk, which holds the certificate store's private key (§9.3), is never snapshotted.
CUSTOM_ROLES = {
    "esVmSnapshotRead": ["compute.snapshots.list", "compute.snapshots.get", "compute.disks.list", "compute.disks.get"],
    "esVmSnapshotSweep": ["compute.snapshots.delete"],
    "esDeployerSnapshots": [
        "compute.snapshots.create", "compute.snapshots.list", "compute.snapshots.get", "compute.disks.get",
        "compute.disks.createSnapshot", "compute.zoneOperations.get", "compute.globalOperations.get",
    ],
    "esVmMintToken": ["iam.serviceAccounts.getAccessToken"],  # on es-app@ only: an access token, no signing
    "esDeployerTags": [
        "artifactregistry.tags.create", "artifactregistry.tags.update", "artifactregistry.tags.delete",
        "artifactregistry.tags.get", "artifactregistry.tags.list",
    ],
}  # fmt: skip


@dataclass(frozen=True)
class Accounts:
    vm: gcp.serviceaccount.Account
    app: gcp.serviceaccount.Account
    ci: gcp.serviceaccount.Account
    deployer: gcp.serviceaccount.Account


def accounts(ctx: Ctx) -> Accounts:
    def account(account_id: str, purpose: str) -> gcp.serviceaccount.Account:
        return gcp.serviceaccount.Account(
            account_id, account_id=account_id, display_name=purpose, project=ctx.settings.project, opts=ctx.opts()
        )

    return Accounts(
        vm=account("es-vm-sa", "es-vm: the VM's own identity"),
        app=account("es-app", "es-app: Cloud Storage from containers, by impersonation"),
        ci=account("es-ci-sa", "es-ci: image push from images.yml, by federation"),
        deployer=account("es-deployer", "es-deployer: deploy.yml's IAP login, by federation"),
    )


def os_login_name(unique_id: str) -> str:
    """A service account's POSIX name under OS Login (``sa_<uniqueId>``): the stack exports es-deployer@'s as
    ``deployerLogin``, which the operator writes to ``/etc/es/deployer`` for install.sh's one sudo rule (§9.9 step 3;
    M4c.4b, ADR-077)."""
    if not unique_id.isdigit() or len(unique_id) > 30:
        raise ValueError(f"not a service account's unique id: {unique_id!r}")
    return f"sa_{unique_id}"


def claims(ctx: Ctx, account: str) -> dict[str, str]:
    """§9.9's claims table for ``es-ci@`` or ``es-deployer@``: every claim the condition compares, by value."""
    s = ctx.settings
    workflow = {"ci": "images.yml", "deployer": "deploy.yml"}[account]
    table = {
        "repository_id": s.github_repository_id,
        "repository_owner_id": s.github_owner_id,
        "ref": "refs/heads/main",
        "event_name": {"ci": "push", "deployer": "workflow_dispatch"}[account],
        "workflow_ref": f"{s.github_repository}/.github/workflows/{workflow}@refs/heads/main",
    }
    if account == "deployer":
        table["actor_id"] = s.operator_github_id  # ids, not names: a new repository under an old name gets nothing
    return table


def condition(table: dict[str, str]) -> str:
    """The attribute condition: each claim compared with its value, all of them required."""
    return " && ".join(f"assertion.{claim} == {_cel_string(value)}" for claim, value in table.items())


def _cel_string(value: str) -> str:
    if any(ch in value for ch in '"\\\n'):
        raise ValueError("a claim value holds a quote, backslash or newline")
    return f'"{value}"'


def _federate(ctx: Ctx, account: str, sa: gcp.serviceaccount.Account) -> None:
    """One pool per account, each with one GitHub provider, so a token one condition admits can impersonate only
    that pool's account."""
    s = ctx.settings
    pool = gcp.iam.WorkloadIdentityPool(
        f"es-github-{account}", project=s.project, workload_identity_pool_id=f"es-github-{account}",
        display_name=f"GitHub Actions: es-{account}", opts=ctx.opts(),
    )  # fmt: skip
    gcp.iam.WorkloadIdentityPoolProvider(
        f"es-github-{account}-provider",
        project=s.project,
        workload_identity_pool_id=pool.workload_identity_pool_id,
        workload_identity_pool_provider_id="github",
        attribute_mapping={"google.subject": "assertion.sub"},
        attribute_condition=condition(claims(ctx, account)),
        oidc=gcp.iam.WorkloadIdentityPoolProviderOidcArgs(issuer_uri=GITHUB_ISSUER),
        opts=ctx.opts(),
    )
    gcp.serviceaccount.IAMMember(
        f"es-{account}-federation", service_account_id=sa.name, role="roles/iam.workloadIdentityUser",
        member=pool.name.apply(lambda name: f"principalSet://iam.googleapis.com/{name}/*"), opts=ctx.opts(),
    )  # fmt: skip


def _object_prefix(bucket: pulumi.Output[str], *prefixes: str) -> pulumi.Output[str]:
    """A condition admitting objects under any of ``prefixes``, and a list call limited to them."""

    def expression(name: str) -> str:
        names = [f'resource.name.startsWith("projects/_/buckets/{name}/objects/{p}")' for p in prefixes]
        lists = [f'api.getAttribute("storage.googleapis.com/objectListPrefix", "").startsWith("{p}")' for p in prefixes]
        bucket_list = f'(resource.type == "storage.googleapis.com/Bucket" && ({" || ".join(lists)}))'
        return " || ".join([*names, bucket_list])

    return bucket.apply(expression)


def grants(ctx: Ctx, who: Accounts, vm: Vm, store: Storage) -> None:
    s = ctx.settings
    project = s.project

    def member(sa: gcp.serviceaccount.Account) -> pulumi.Output[str]:
        return sa.email.apply(lambda email: f"serviceAccount:{email}")

    roles = {
        role_id: gcp.projects.IAMCustomRole(
            role_id, project=project, role_id=role_id, title=role_id, permissions=perms, opts=ctx.opts()
        )
        for role_id, perms in CUSTOM_ROLES.items()
    }

    def on_project(name: str, role: str | pulumi.Output[str], sa: gcp.serviceaccount.Account,
                   cond: gcp.projects.IAMMemberConditionArgs | None = None) -> None:  # fmt: skip
        gcp.projects.IAMMember(name, project=project, role=role, member=member(sa), condition=cond, opts=ctx.opts())

    def on_bucket(name: str, bucket: gcp.storage.Bucket, role: str, sa: gcp.serviceaccount.Account, *,
                  cond: pulumi.Output[str] | None = None, title: str = "") -> None:  # fmt: skip
        gcp.storage.BucketIAMMember(
            name, bucket=bucket.name, role=role, member=member(sa), opts=ctx.opts(),
            condition=gcp.storage.BucketIAMMemberConditionArgs(title=title, expression=cond) if cond else None,
        )  # fmt: skip

    # es-vm@: logs and metrics; pull from `es`; read the secrets; list snapshots and disks; delete `predeploy-*`;
    # read `control/`; create, list and read in the backup bucket (never delete or overwrite); mint for es-app@ only.
    on_project("es-vm-logs", "roles/logging.logWriter", who.vm)
    on_project("es-vm-metrics", "roles/monitoring.metricWriter", who.vm)
    on_project("es-vm-snapshot-read", roles["esVmSnapshotRead"].name, who.vm)
    on_project(
        "es-vm-snapshot-sweep", roles["esVmSnapshotSweep"].name, who.vm,
        gcp.projects.IAMMemberConditionArgs(
            title="predeploy snapshots only",
            expression=f'resource.name.startsWith("projects/{project}/global/snapshots/predeploy-")',
        ),
    )  # fmt: skip
    gcp.artifactregistry.RepositoryIamMember(
        "es-vm-pull", project=project, location=s.region, repository=store.repository.repository_id,
        role="roles/artifactregistry.reader", member=member(who.vm), opts=ctx.opts(),
    )  # fmt: skip
    for name, secret in store.secrets.items():
        gcp.secretmanager.SecretIamMember(
            f"es-vm-read-{name}", project=project, secret_id=secret.secret_id,
            role="roles/secretmanager.secretAccessor", member=member(who.vm), opts=ctx.opts(),
        )  # fmt: skip
    on_bucket("es-vm-control-read", store.control, "roles/storage.objectViewer", who.vm,
              cond=_object_prefix(store.control.name, "control/"), title="control/ only")  # fmt: skip
    on_bucket("es-vm-backup-create", store.backup, "roles/storage.objectCreator", who.vm)
    on_bucket("es-vm-backup-read", store.backup, "roles/storage.objectViewer", who.vm)
    gcp.serviceaccount.IAMMember(
        "es-vm-mints-es-app", service_account_id=who.app.name, role=roles["esVmMintToken"].name,
        member=member(who.vm), opts=ctx.opts(),
    )  # fmt: skip

    # es-app@: create, list and read `safety/`; list and read `userstate/manifests/`; nothing else.
    on_bucket("es-app-safety-create", store.backup, "roles/storage.objectCreator", who.app,
              cond=_object_prefix(store.backup.name, "safety/"), title="safety/ only")  # fmt: skip
    on_bucket("es-app-backup-read", store.backup, "roles/storage.objectViewer", who.app,
              cond=_object_prefix(store.backup.name, "safety/", "userstate/manifests/"),
              title="safety/ and userstate/manifests/ only")  # fmt: skip

    # es-ci@: push to `es`, by federation.
    gcp.artifactregistry.RepositoryIamMember(
        "es-ci-push", project=project, location=s.region, repository=store.repository.repository_id,
        role="roles/artifactregistry.writer", member=member(who.ci), opts=ctx.opts(),
    )  # fmt: skip
    _federate(ctx, "ci", who.ci)

    # es-deployer@: create and list snapshots; read and tag `es` images; IAP tunnel and OS Login (no administrator
    # rights) to es-vm, acting as es-vm@ (assumed until M4c.10); by federation.
    on_project(
        "es-deployer-snapshots", roles["esDeployerSnapshots"].name, who.deployer,
        gcp.projects.IAMMemberConditionArgs(
            title="disk es-data only",
            expression='resource.type != "compute.googleapis.com/Disk" || resource.name.endsWith("/disks/es-data")',
        ),
    )  # fmt: skip
    for name, role in (("read", "roles/artifactregistry.reader"), ("tag", roles["esDeployerTags"].name)):
        gcp.artifactregistry.RepositoryIamMember(
            f"es-deployer-{name}", project=project, location=s.region, repository=store.repository.repository_id,
            role=role, member=member(who.deployer), opts=ctx.opts(),
        )  # fmt: skip
    gcp.iap.TunnelInstanceIAMMember(
        "es-deployer-iap", project=project, zone=s.zone, instance=vm.instance.name,
        role="roles/iap.tunnelResourceAccessor", member=member(who.deployer), opts=ctx.opts(),
    )  # fmt: skip
    gcp.compute.InstanceIAMMember(
        "es-deployer-oslogin", project=project, zone=s.zone, instance_name=vm.instance.name,
        role="roles/compute.osLogin", member=member(who.deployer), opts=ctx.opts(),
    )  # fmt: skip
    gcp.serviceaccount.IAMMember(
        "es-deployer-acts-as-es-vm", service_account_id=who.vm.name, role="roles/iam.serviceAccountUser",
        member=member(who.deployer), opts=ctx.opts(),
    )  # fmt: skip
    _federate(ctx, "deployer", who.deployer)
