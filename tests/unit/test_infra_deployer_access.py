"""The permission model of ``deploy.yml``'s login (M4c.9c; ADR-084; Part 09 §9.1 ``es-deployer@``, §9.9; REQ-D1-19,
REQ-D1-17 cited): every command ``ops/ci/deploy.py`` runs on the deploy and rollback paths, looked up in a table of
what it needs, against what ``es-deployer@`` is granted in the Pulumi program under mocks.

An invariant over the program and the script, never a pin of a living record: a new command with no row, a need no
binding meets at its scope, or a binding whose condition this model cannot read fails here. Run 51837972478 is the
case it exists for: ``gcloud compute ssh`` reads the project (``compute.projects.get``), and ``roles/compute.osLogin``
bound on the instance ``es-vm`` does not give that on the project.

Resources are symbolic (``project``, ``instance es-vm``, ``account es-vm-sa``, ``repository es``, ``disk es-data``,
``disk boot``, ``snapshot``, ``zone operation``), because the unit fake's project id and the mocks' differ. A project
binding covers every resource in the project; no other binding covers anything but its own resource.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from es_infra.iam import CUSTOM_ROLES

from tests.support.infra import recorded
from tests.unit.test_ci_deploy import PATHS, _main, path_fake

SDK = "Cloud SDK 594.0.1"  # the source read for the rows below (lib/surface, lib/googlecloudsdk), 2026-12-25

# Predefined roles: only the permissions the table needs, as `gcloud iam roles describe roles/<role>` printed them on
# 2026-12-25 (no project named). A dated assumption about Google's roles, not a living-record pin: Google may add
# permissions to a predefined role; a removal of one of these would show live, at the next deploy.yml.
PREDEFINED = {
    "roles/compute.osLogin": {"compute.instances.get", "compute.instances.osLogin", "compute.projects.get"},
    "roles/iap.tunnelResourceAccessor": {"iap.tunnelInstances.accessViaIAP", "iap.tunnelDestGroups.accessViaIAP"},
    "roles/iam.serviceAccountUser": {"iam.serviceAccounts.actAs"},
    "roles/artifactregistry.reader": {
        "artifactregistry.repositories.get", "artifactregistry.tags.get", "artifactregistry.tags.list",
        "artifactregistry.versions.get",
    },
}  # fmt: skip

# Conditions, per resource, as read by hand from each expression (CEL is not evaluated here). An expression with no
# entry fails the test, so a new condition is modelled before it counts.
CONDITIONS = {
    'resource.type != "compute.googleapis.com/Disk" || resource.name.endsWith("/disks/es-data")': (
        lambda resource: not resource.startswith("disk ") or resource == "disk es-data"
    ),
}

Need = tuple[str, str]  # (permission, symbolic resource)
REPO_ES = "repository es"

# argv prefix -> (its needs, the source of the row). Longest prefix wins; an argv with no row fails.
TABLE: dict[tuple[str, ...], tuple[tuple[Need, ...], str]] = {
    ("gcloud", "version"): ((), "local: prints the SDK's components"),
    ("git", "ls-tree"): ((), "local: the checkout's full history"),
    ("ssh-keygen",): ((), "local: writes a key pair in the run directory"),
    ("gcloud", "compute", "os-login", "ssh-keys", "add"): (
        (),
        f"{SDK} surface/compute/os_login/ssh_keys/add.py Run: ImportSshPublicKey on users/<--account>, projectId from "
        "--project; the caller's own profile, no IAM permission named (its live acceptance is listed: D-M4c.9c-1)",
    ),
    ("gcloud", "compute", "os-login", "ssh-keys", "remove"): (
        (),
        f"{SDK} surface/compute/os_login/ssh_keys/remove.py Run: GetLoginProfile, DeleteSshPublicKey on the caller's "
        "own profile (live-unverified, listed; a failure only warns)",
    ),
    ("ssh",): (
        (
            ("iap.tunnelInstances.accessViaIAP", "instance es-vm"),  # the ProxyCommand's tunnel
            ("compute.instances.osLogin", "instance es-vm"),  # the guest's OS Login check
            ("iam.serviceAccounts.actAs", "account es-vm-sa"),  # es-vm runs as es-vm@
        ),
        f"{SDK} surface/compute/start_iap_tunnel.py _GetTargetArgs: with --zone, no Compute call before connecting; "
        "OS Login's documented check for a login to an instance with a service account; role descriptions above",
    ),
    ("gcloud", "compute", "ssh"): (
        (("compute.instances.get", "instance es-vm"), ("compute.projects.get", "project")),
        f"{SDK} surface/compute/ssh.py Run: GetInstance, then GetProject (refused live in run 51837972478)",
    ),
    ("gcloud", "compute", "snapshots", "describe"): (
        (("compute.snapshots.get", "snapshot"),),
        f"{SDK} surface/compute/snapshots/describe.py: ComputeSnapshotsGetRequest",
    ),
    ("gcloud", "compute", "disks", "snapshot"): (
        (
            ("compute.disks.createSnapshot", "disk es-data"),
            ("compute.snapshots.create", "snapshot"),
            ("compute.snapshots.get", "snapshot"),
            ("compute.zoneOperations.get", "zone operation"),
        ),
        f"{SDK} surface/compute/disks/snapshot.py: the four permissions its help names",
    ),
    ("gcloud", "artifacts", "docker", "images", "describe"): (
        (
            ("artifactregistry.repositories.get", REPO_ES),
            ("artifactregistry.tags.get", REPO_ES),
            ("artifactregistry.versions.get", REPO_ES),
        ),
        f"{SDK} command_lib/artifacts/docker_util.py DescribeDockerImage, DockerUrlToVersion; containeranalysis_util "
        "GetImageSummaryMetadata catches the Service Usage denial, and no --show-* flag asks for occurrences",
    ),
    ("gcloud", "artifacts", "docker", "tags", "add"): (
        (
            ("artifactregistry.repositories.get", REPO_ES),
            ("artifactregistry.tags.get", REPO_ES),
            ("artifactregistry.tags.create", REPO_ES),
            ("artifactregistry.tags.delete", REPO_ES),  # when the tag exists (a re-run)
        ),
        f"{SDK} command_lib/artifacts/docker_util.py AddDockerTag: _ValidateDockerRepo, GetTag, DeleteTag, "
        "CreateDockerTag",
    ),
    ("gcloud", "artifacts", "docker", "tags", "list"): (
        (("artifactregistry.repositories.get", REPO_ES), ("artifactregistry.tags.list", REPO_ES)),
        f"{SDK} command_lib/artifacts/docker_util.py ListDockerTags: _ValidateDockerRepo, the image's tags",
    ),
    ("gcloud", "artifacts", "docker", "tags", "delete"): (
        (("artifactregistry.repositories.get", REPO_ES), ("artifactregistry.tags.delete", REPO_ES)),
        f"{SDK} command_lib/artifacts/docker_util.py DeleteDockerTag: _ValidateDockerRepo, DeleteTag",
    ),
}

Grant = tuple[str, frozenset[str], str]  # (symbolic resource, permissions, condition expression or "")


# The scope of each IAM member type the program binds es-deployer@ with, read from its inputs (as
# tests/unit/test_infra_iam.py's `_bindings` reads the same registrations). A type with no entry fails the test.
SCOPES: dict[str, Callable[[dict[str, Any]], str]] = {
    "gcp:projects/iAMMember:IAMMember": lambda _: "project",
    "gcp:artifactregistry/repositoryIamMember:RepositoryIamMember": lambda i: f"repository {i['repository']}",
    "gcp:iap/tunnelInstanceIAMMember:TunnelInstanceIAMMember": lambda i: f"instance {i['instance']}",
    "gcp:compute/instanceIAMMember:InstanceIAMMember": lambda i: f"instance {i['instanceName']}",
    "gcp:serviceaccount/iAMMember:IAMMember": (
        lambda i: f"account {str(i['serviceAccountId']).rsplit('/', 1)[-1].split('@')[0]}"
    ),
}


def _permissions(role: str) -> frozenset[str]:
    if role.startswith("projects/") and "/roles/" in role:
        return frozenset(CUSTOM_ROLES[role.rsplit("/", 1)[1]])
    assert role in PREDEFINED, f"a predefined role this model has no pinned subset for: {role}"
    return frozenset(PREDEFINED[role])


def deployer_grants() -> list[Grant]:
    out = []
    for r in recorded():
        if r.type.endswith(("IAMMember", "IamMember")) and str(r.inputs["member"]).startswith(
            "serviceAccount:es-deployer@"
        ):
            cond = (r.inputs.get("condition") or {}).get("expression", "")
            assert cond == "" or cond in CONDITIONS, f"a condition this model cannot read: {cond}"
            assert r.type in SCOPES, f"a binding of es-deployer@ this model has no scope for: {r.type}"
            out.append((SCOPES[r.type](r.inputs), _permissions(r.inputs["role"]), cond))
    return out


def _covers(grant: Grant, need: Need) -> bool:
    where, permissions, cond = grant
    permission, resource = need
    if permission not in permissions or where not in ("project", resource):  # a child never covers its parent
        return False
    if cond:
        assert cond in CONDITIONS, f"a condition this model cannot read: {cond}"
        return bool(CONDITIONS[cond](resource))
    return True


def unmet(needs: tuple[Need, ...], grants: list[Grant]) -> list[Need]:
    return [n for n in needs if not any(_covers(g, n) for g in grants)]


def row(argv: list[str]) -> tuple[Need, ...]:
    keys = [k for k in TABLE if tuple(argv[: len(k)]) == k]
    assert keys, f"a command with no row in the permission model: {argv[:6]}"
    return TABLE[max(keys, key=len)][0]


def _run(path: str) -> tuple[int, list[list[str]]]:
    fake, action = path_fake(path)
    return _main(fake, action), fake.calls


def _argvs(path: str) -> Iterator[list[str]]:
    code, calls = _run(path)
    assert code == 0
    yield from calls


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.unit.test_ci_deploy import PROJECT, ZONE

    monkeypatch.setenv("ES_GCP_PROJECT", PROJECT)
    monkeypatch.setenv("ES_GCP_ZONE", ZONE)


@pytest.mark.parametrize("path", PATHS)
def test_every_command_on_the_path_is_permitted_to_es_deployer(path: str) -> None:
    grants = deployer_grants()
    code, calls = _run(path)  # every argv, the ones of a run that failed included, so the model names the need
    missing = {(argv[0], *argv[1:5]): unmet(row(argv), grants) for argv in calls}
    assert {k: v for k, v in missing.items() if v} == {}
    assert code == 0


def test_the_paths_cover_every_row_but_the_old_login() -> None:
    """Each row is used: the first deploy snapshots, the five-release deploy prunes, the rollback describes."""
    used = {max((k for k in TABLE if tuple(a[: len(k)]) == k), key=len) for p in PATHS for a in _argvs(p)}
    assert set(TABLE) - used == {("gcloud", "compute", "ssh")}


def test_the_old_login_is_not_permitted_because_the_instance_binding_does_not_reach_the_project() -> None:
    """Run 51837972478: compute.projects.get is in roles/compute.osLogin, but bound on es-vm, not on the project."""
    grants = deployer_grants()
    assert unmet(row(["gcloud", "compute", "ssh", "es-vm"]), grants) == [("compute.projects.get", "project")]
    assert any(w == "instance es-vm" and "compute.projects.get" in p for w, p, _ in grants)


def test_the_snapshot_condition_admits_es_data_and_never_the_boot_disk() -> None:
    grants = deployer_grants()
    assert unmet((("compute.disks.createSnapshot", "disk es-data"),), grants) == []
    assert unmet((("compute.disks.createSnapshot", "disk boot"),), grants) == [("compute.disks.createSnapshot",
                                                                                   "disk boot")]  # fmt: skip


def test_an_unmodelled_command_fails_the_model() -> None:
    with pytest.raises(AssertionError, match="no row"):
        row(["gcloud", "compute", "instances", "describe", "es-vm"])
