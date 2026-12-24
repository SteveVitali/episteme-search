"""The identities of Part 09 §9.1 and every binding, under Pulumi mocks (REQ-D1-01, REQ-D1-17, REQ-D1-21)."""

from __future__ import annotations

import re

import pytest
from es_infra.capper import CUSTOM_ROLES as CAPPER_ROLES
from es_infra.iam import CUSTOM_ROLES, os_login_name

from tests.support.infra import Recorded, recorded
from tests.support.pins import REPO_ROOT

BACKUP = "es-mock-project-es-backup"
CONTROL = "es-mock-project-es-control"
EVAL = "es-mock-project-es-eval"
EMAIL = "{}@es-mock-project.iam.gserviceaccount.com"


def _bindings(run: Recorded) -> list[tuple[str, str, str, str]]:
    """(account, resource, role, condition) for every IAM member binding the program registers."""
    out = []
    for r in run:
        if r.type.endswith(("IAMMember", "IamMember")):
            member = r.inputs["member"]
            account = member.removeprefix("serviceAccount:").split("@")[0] if "@" in member else member
            where = next((str(r.inputs[k]) for k in ("bucket", "secretId", "repository", "instance", "instanceName",
                                                      "serviceAccountId") if k in r.inputs), "project")  # fmt: skip
            out.append((account, where, r.inputs["role"], (r.inputs.get("condition") or {}).get("expression", "")))
    return out


def test_the_five_accounts_of_the_identities_table() -> None:
    accounts = {r.inputs["accountId"] for r in recorded().of("gcp:serviceaccount/account:Account")}
    # §9.1 as amended by Q-108: the roles es-vm@ and es-ci@ have the ids es-vm-sa and es-ci-sa; es-capper@ since M4c.2.
    assert accounts == {"es-vm-sa", "es-app", "es-ci-sa", "es-deployer", "es-capper"}


# GCP's rule for a service account's id: 6 to 30 characters, a lowercase letter first, then lowercase letters, digits
# or hyphens, a letter or digit last. The mocks accept any id, so this is the only guard short of a live run (M4c.9a:
# GCP refused `es-vm` and `es-ci` at the first `pulumi up`; Q-108, ADR-082).
GCP_ACCOUNT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


def test_every_account_id_is_one_gcp_accepts() -> None:
    ids = [r.inputs["accountId"] for r in recorded().of("gcp:serviceaccount/account:Account")]
    assert len(ids) == 5
    assert [i for i in ids if not GCP_ACCOUNT_ID.fullmatch(i)] == []


@pytest.mark.parametrize(
    ("account_id", "accepted"),
    [("es-vm", False), ("es-ci", False), ("es-vm-sa", True), ("es-app", True), ("a" * 30, True), ("a" * 31, False),
     ("1es-app", False), ("es-app-", False), ("es_app1", False), ("Es-app", False)],
)  # fmt: skip
def test_the_account_id_rule_is_gcps(account_id: str, accepted: bool) -> None:
    assert bool(GCP_ACCOUNT_ID.fullmatch(account_id)) is accepted


def test_no_service_account_key_exists_anywhere() -> None:
    run = recorded()
    assert not [r for r in run if r.type.startswith("gcp:serviceaccount/key:") or "privateKey" in r.inputs]


def test_es_vm_holds_exactly_its_grants() -> None:
    vm = sorted((w, role, c != "") for a, w, role, c in _bindings(recorded()) if a == "es-vm-sa")
    assert vm == sorted([
        ("project", "roles/logging.logWriter", False),
        ("project", "roles/monitoring.metricWriter", False),
        ("project", "projects/es-mock-project/roles/esVmSnapshotRead", False),
        ("project", "projects/es-mock-project/roles/esVmSnapshotSweep", True),
        ("es", "roles/artifactregistry.reader", False),
        *[(name, "roles/secretmanager.secretAccessor", False) for name in
          ("es-anthropic", "es-voyage", "es-github-oauth", "es-app-keys", "es-db", "es-legal")],
        (CONTROL, "roles/storage.objectViewer", True),
        (BACKUP, "roles/storage.objectCreator", False),
        (BACKUP, "roles/storage.objectViewer", False),
        (f"projects/es-mock-project/serviceAccounts/{EMAIL.format('es-app')}",
         "projects/es-mock-project/roles/esVmMintToken", False),
    ])  # fmt: skip
    roles = {
        r.inputs["roleId"]: r.inputs["permissions"] for r in recorded().of("gcp:projects/iAMCustomRole:IAMCustomRole")
    }
    assert roles == CUSTOM_ROLES | CAPPER_ROLES  # es-capper@'s two: tests/unit/test_infra_capper.py
    assert roles["esVmSnapshotSweep"] == ["compute.snapshots.delete"]
    assert set(roles["esVmSnapshotRead"]) == {"compute.snapshots.list", "compute.snapshots.get",
                                              "compute.disks.list", "compute.disks.get"}  # fmt: skip


def test_the_sweep_may_delete_only_predeploy_snapshots() -> None:
    (cond,) = [c for a, _, role, c in _bindings(recorded()) if role.endswith("/esVmSnapshotSweep")]
    assert cond == 'resource.name.startsWith("projects/es-mock-project/global/snapshots/predeploy-")'


def test_neither_vm_account_can_delete_or_overwrite_in_the_backup_bucket() -> None:
    backup = [(a, role) for a, w, role, _ in _bindings(recorded()) if w == BACKUP]
    # objectCreator creates and never deletes; an overwrite needs delete. No admin, user or legacy role.
    assert {role for _, role in backup} <= {"roles/storage.objectCreator", "roles/storage.objectViewer"}
    assert {a for a, _ in backup} == {"es-vm-sa", "es-app"}
    assert not [b for b in _bindings(recorded()) if b[1] == EVAL]  # the evaluation bucket is the operator's


def test_es_app_reaches_only_safety_and_userstate_manifests() -> None:
    app = {role: c for a, w, role, c in _bindings(recorded()) if a == "es-app"}
    assert set(app) == {"roles/storage.objectCreator", "roles/storage.objectViewer"}
    creator, viewer = app["roles/storage.objectCreator"], app["roles/storage.objectViewer"]
    assert f'buckets/{BACKUP}/objects/safety/"' in creator and "userstate" not in creator
    assert f'buckets/{BACKUP}/objects/safety/"' in viewer
    assert f'buckets/{BACKUP}/objects/userstate/manifests/"' in viewer
    assert '"userstate/hourly/' not in viewer and '"userstate/"' not in viewer
    # es-vm@ mints tokens for es-app@ and for no one else; nobody mints for es-vm@.
    minters = [(a, w) for a, w, role, _ in _bindings(recorded()) if "TokenCreator" in role or "MintToken" in role]
    assert minters == [("es-vm-sa", f"projects/es-mock-project/serviceAccounts/{EMAIL.format('es-app')}")]
    assert CUSTOM_ROLES["esVmMintToken"] == ["iam.serviceAccounts.getAccessToken"]  # no signBlob, signJwt or ID token


def test_es_vm_reads_only_control_in_the_control_bucket() -> None:
    (cond,) = [c for a, w, _, c in _bindings(recorded()) if a == "es-vm-sa" and w == CONTROL]
    assert cond == (
        f'resource.name.startsWith("projects/_/buckets/{CONTROL}/objects/control/") || '
        '(resource.type == "storage.googleapis.com/Bucket" && '
        '(api.getAttribute("storage.googleapis.com/objectListPrefix", "").startsWith("control/")))'
    )


def test_ci_and_deployer_grants() -> None:
    by = _bindings(recorded())
    ci = sorted((w, role) for a, w, role, _ in by if a == "es-ci-sa")
    assert ci == [("es", "roles/artifactregistry.writer")]
    deployer = sorted((w, role) for a, w, role, _ in by if a == "es-deployer")
    assert deployer == sorted([
        ("project", "projects/es-mock-project/roles/esDeployerSnapshots"),  # its condition: below
        ("es", "roles/artifactregistry.reader"),
        ("es", "projects/es-mock-project/roles/esDeployerTags"),
        ("es-vm", "roles/iap.tunnelResourceAccessor"),  # the instance es-vm, not its account
        ("es-vm", "roles/compute.osLogin"),  # not osAdminLogin: no administrator rights
        (f"projects/es-mock-project/serviceAccounts/{EMAIL.format('es-vm-sa')}", "roles/iam.serviceAccountUser"),
    ])  # fmt: skip
    assert not [b for b in by if "admin" in b[2].lower() or b[2] in {"roles/owner", "roles/editor"}]


def test_the_deployer_snapshots_only_es_data_never_the_boot_disk() -> None:
    """The boot disk holds the certificate store's private key (§9.3): no account may snapshot it."""
    (cond,) = [c for a, _, role, c in _bindings(recorded()) if role.endswith("/esDeployerSnapshots")]
    assert cond == 'resource.type != "compute.googleapis.com/Disk" || resource.name.endsWith("/disks/es-data")'
    creators = [role for a, _, role, _ in _bindings(recorded()) if "Snapshots" in role or "compute" in role]
    assert all(r.endswith(("esDeployerSnapshots", "esVmSnapshotRead", "esVmSnapshotSweep", "compute.osLogin"))
               for r in creators)  # fmt: skip
    assert "compute.disks.createSnapshot" not in CUSTOM_ROLES["esVmSnapshotRead"] + CUSTOM_ROLES["esVmSnapshotSweep"]


def test_the_deployer_s_os_login_name_is_exported_for_its_sudo_rule() -> None:
    """M4c.4b: install.sh's sudo rule names `sa_<uniqueId>` (OS Login's POSIX name for a service account), which the
    stack exports as `deployerLogin` and the operator writes to /etc/es/deployer."""
    assert os_login_name("112233445566778899001") == "sa_112233445566778899001"
    for bad in ("", "sa_1", "12a", "1" * 31, "1; rm"):
        with pytest.raises(ValueError, match="unique id"):
            os_login_name(bad)
    source = (REPO_ROOT / "ops/infra/es_infra/__init__.py").read_text(encoding="utf-8")
    assert 'pulumi.export("deployerLogin", who.deployer.unique_id.apply(os_login_name))' in source
    install = (REPO_ROOT / "ops/vm/install.sh").read_text(encoding="utf-8")
    assert "^sa_[0-9]{1,30}$" in install  # the pattern install.sh accepts is the one this name meets
