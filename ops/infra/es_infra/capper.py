"""``es-capper`` on ``es-budget-topic``: the function, its identity, its two roles and its one-object grant (Part 09
§9.1 ``es-capper@`` row and "One replaceable object", §9.2; REQ-D1-03; REQ-D1-01's §9.2 share; ADR-072).

- ``es-capper@`` may get and stop instances (``esCapper``) and replace ``control/gcp-budget.json`` in the control
  bucket: ``esCapperControl`` holds create and delete, bound under a condition on that one object name. It holds no
  billing permission and nothing that starts, deletes or creates an instance.
- The function runs as ``es-capper@`` (Python 3.14, one instance at a time, internal ingress), and its Pub/Sub trigger
  invokes it as ``es-capper@`` too, with ``run.invoker`` on its own service only, so the Compute Engine default
  account (an Editor) is neither its runtime nor its trigger identity. The build runs under the project's default
  build account (ADR-072 decision 4).
- The source archive is ``ops/capper/``'s Python files, ``es/__init__.py`` and ``es/clock.py`` (I-12) and a
  requirements file with hashes derived from ``uv.lock``: the Functions Framework's closure on the function's
  platform, so the one lock governs the function too (§11.3). Its object name carries the content's digest, so a
  change redeploys the function.
"""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path
from typing import Any

import pulumi
import pulumi_gcp as gcp
from packaging.markers import Marker

from es_infra.base import Ctx
from es_infra.settings import CAPPER_TARGETS
from es_infra.storage import Storage

__all__ = [
    "CONTROL_OBJECT", "CUSTOM_ROLES", "DRILL_TARGET_WARNING", "ENTRY_POINT", "RUNTIME", "capper", "requirements",
    "source_files",
]  # fmt: skip

REPO = Path(__file__).resolve().parents[3]
CAPPER_DIR = REPO / "ops" / "capper"
SHARED = ("es/__init__.py", "es/clock.py")  # the function reads the time through es.clock (I-12)
LOCK = REPO / "uv.lock"
FRAMEWORK = "functions-framework"
RUNTIME = "python314"  # Cloud Run functions' Python 3.14 (google-24 stack), the project's Python (§11.3)
ENTRY_POINT = "es_capper"  # ops/capper/main.py
PUBSUB_EVENT = "google.cloud.pubsub.topic.v1.messagePublished"
CONTROL_OBJECT = "control/gcp-budget.json"  # es_capper.core.CONTROL_OBJECT; §9.2
DRILL_TARGET_WARNING = (
    "es-capper targets es-drill (es-infra:capperInstance), not es-vm: set the key back after the live capper test"
)
CUSTOM_ROLES = {
    "esCapper": ["compute.instances.get", "compute.instances.stop"],
    "esCapperControl": ["storage.objects.create", "storage.objects.delete"],  # a replacement needs both (O1)
}
# The function's platform, for the lock's environment markers: CPython 3.14 on Linux x86-64.
PLATFORM = {
    "implementation_name": "cpython", "implementation_version": "3.14.0", "os_name": "posix",
    "platform_machine": "x86_64", "platform_python_implementation": "CPython", "platform_release": "",
    "platform_system": "Linux", "platform_version": "", "python_full_version": "3.14.0", "python_version": "3.14",
    "sys_platform": "linux",
}  # fmt: skip


def requirements(lock_text: str | None = None) -> str:
    """The Functions Framework and its closure on ``PLATFORM``, each pinned to ``uv.lock``'s version with every hash
    the lock records (pip then installs in hash-checking mode)."""
    lock = tomllib.loads(lock_text if lock_text is not None else LOCK.read_text(encoding="utf-8"))
    if lock.get("version") != 1:
        raise ValueError(f"uv.lock version {lock.get('version')!r}: this reader knows version 1")
    packages: dict[str, dict[str, Any]] = {}
    forked = set()
    for p in lock["package"]:
        forked |= {p["name"]} & packages.keys()
        packages[p["name"]] = p
    wanted: set[str] = set()
    todo = [FRAMEWORK]
    while todo:
        name = todo.pop()
        if name in wanted:
            continue
        if name in forked:
            raise ValueError(f"uv.lock holds more than one {name}: the function's lock follows one version")
        wanted.add(name)
        for dep in packages[name].get("dependencies", []):
            if "extra" in dep:
                raise ValueError(f"{name} needs {dep['name']} with an extra: the function's lock follows no extra")
            if "marker" not in dep or Marker(dep["marker"]).evaluate(PLATFORM):
                todo.append(dep["name"])
    entries = []
    for name in sorted(wanted):
        p = packages[name]
        hashes = sorted({d["hash"] for d in [p.get("sdist"), *p.get("wheels", [])] if d})
        entries.append(" \\\n".join([f"{name}=={p['version']}", *(f"    --hash={h}" for h in hashes)]))
    head = "# Derived from uv.lock by ops/infra/es_infra/capper.py at deploy time; not committed.\n"
    return head + "\n".join(entries) + "\n"


def source_files() -> dict[str, bytes]:
    """The function's source tree: archive path to content."""
    files = {
        p.relative_to(CAPPER_DIR).as_posix(): p.read_bytes()
        for p in sorted(CAPPER_DIR.rglob("*.py"))
        if "__pycache__" not in p.parts
    }
    files |= {rel: (REPO / rel).read_bytes() for rel in SHARED}
    files["requirements.txt"] = requirements().encode()
    return files


def _digest(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    return h.hexdigest()


def capper(ctx: Ctx, topic: gcp.pubsub.Topic, store: Storage) -> gcp.cloudfunctionsv2.Function:
    s = ctx.settings
    if s.capper_instance != CAPPER_TARGETS[0]:
        pulumi.log.warn(DRILL_TARGET_WARNING)
    sa = gcp.serviceaccount.Account(
        "es-capper", account_id="es-capper", project=s.project, opts=ctx.opts(),
        display_name="es-capper: stops the VM at the stop ratio; replaces the control file",
    )  # fmt: skip
    member = sa.email.apply(lambda email: f"serviceAccount:{email}")
    roles = {
        role_id: gcp.projects.IAMCustomRole(
            role_id, project=s.project, role_id=role_id, title=role_id, permissions=perms, opts=ctx.opts()
        )
        for role_id, perms in CUSTOM_ROLES.items()
    }
    grants = [
        gcp.projects.IAMMember(
            "es-capper-compute", project=s.project, role=roles["esCapper"].name, member=member, opts=ctx.opts()
        ),
        gcp.storage.BucketIAMMember(
            "es-capper-control", bucket=store.control.name, role=roles["esCapperControl"].name, member=member,
            condition=gcp.storage.BucketIAMMemberConditionArgs(
                title=f"{CONTROL_OBJECT} only",
                expression=store.control.name.apply(
                    lambda bucket: f'resource.name == "projects/_/buckets/{bucket}/objects/{CONTROL_OBJECT}"'
                ),
            ),
            opts=ctx.opts(),
        ),
    ]  # fmt: skip
    files = source_files()
    archive = gcp.storage.BucketObject(
        "es-capper-source", bucket=store.source.name, name=f"es-capper-{_digest(files)[:16]}.zip",
        source=pulumi.AssetArchive({name: pulumi.StringAsset(body.decode("utf-8")) for name, body in files.items()}),
        opts=ctx.opts(),
    )  # fmt: skip
    function = gcp.cloudfunctionsv2.Function(
        "es-capper",
        name="es-capper",
        project=s.project,
        location=s.region,
        description="Part 09 §9.2: the budget capper on es-budget-topic",
        build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
            runtime=RUNTIME,
            entry_point=ENTRY_POINT,
            source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
                storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                    bucket=store.source.name, object=archive.name
                )
            ),
        ),
        service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
            service_account_email=sa.email,
            max_instance_count=1,  # one event at a time: the object is replaced in order
            available_memory="256M",
            timeout_seconds=60,
            ingress_settings="ALLOW_INTERNAL_ONLY",  # Eventarc's push only
            all_traffic_on_latest_revision=True,
            environment_variables={
                "ES_CAPPER_PROJECT": s.project,
                "ES_CAPPER_ZONE": s.zone,
                "ES_CAPPER_INSTANCE": s.capper_instance,
                "ES_CAPPER_BUCKET": store.control.name,
                "ES_CAPPER_STOP_RATIO": s.capper_stop_ratio,
            },
        ),
        event_trigger=gcp.cloudfunctionsv2.FunctionEventTriggerArgs(
            trigger_region=s.region,
            event_type=PUBSUB_EVENT,
            pubsub_topic=topic.id,
            retry_policy="RETRY_POLICY_RETRY",  # a failed write or stop is retried (es_capper.core)
            service_account_email=sa.email,
        ),
        opts=ctx.opts(depends_on=grants),
    )
    gcp.cloudrunv2.ServiceIamMember(
        "es-capper-invoker", project=s.project, location=s.region, name=function.name, role="roles/run.invoker",
        member=member, opts=ctx.opts(),
    )  # fmt: skip
    return function
