"""``es-capper``'s resources under Pulumi mocks (Part 09 §9.1 ``es-capper@`` and "One replaceable object", §9.2;
REQ-D1-03's least-privilege role; REQ-D1-01's §9.2 capper, which M4c.2 discharges)."""

from __future__ import annotations

import io
import re
import sys
import tomllib
import zipfile
from typing import Any

import pulumi
import pytest
from es_capper import core
from es_infra.capper import CONTROL_OBJECT, DRILL_TARGET_WARNING, requirements, source_files
from es_infra.settings import SettingsError, settings_from

from es.config.quotas import load_quotas
from tests.support.infra import STACK_CONFIG, Recorded, recorded, run_program
from tests.support.pins import REPO_ROOT

EMAIL = "{}@es-mock-project.iam.gserviceaccount.com".format("es-capper")  # the mocks' address (synthetic)
CAPPER = f"serviceAccount:{EMAIL}"
CONTROL = "es-mock-project-es-control"


def _held(run: Recorded) -> list[dict[str, Any]]:
    return [r.inputs for r in run if r.type.endswith(("IAMMember", "IamMember")) and r.inputs["member"] == CAPPER]


def _permissions(run: Recorded, role: str) -> list[str]:
    roles = {f"projects/es-mock-project/roles/{r.inputs['roleId']}": r.inputs["permissions"]
             for r in run.of("gcp:projects/iAMCustomRole:IAMCustomRole")}  # fmt: skip
    return list(roles.get(role, [f"<predefined {role}>"]))


def test_es_capper_holds_get_and_stop_and_the_one_object_and_nothing_else() -> None:
    run = recorded()
    (account,) = [r for r in run.of("gcp:serviceaccount/account:Account") if r.inputs["accountId"] == "es-capper"]
    assert account.inputs["project"] == "es-mock-project"
    held = sorted((b["role"], b.get("bucket", b.get("name", "project"))) for b in _held(run))
    assert held == [
        ("projects/es-mock-project/roles/esCapper", "project"),
        ("projects/es-mock-project/roles/esCapperControl", CONTROL),
        ("roles/run.invoker", "es-capper"),  # its own service only: the trigger invokes the function as es-capper@
    ]
    assert _permissions(run, "projects/es-mock-project/roles/esCapper") == ["compute.instances.get",
                                                                           "compute.instances.stop"]  # fmt: skip
    assert _permissions(run, "projects/es-mock-project/roles/esCapperControl") == ["storage.objects.create",
                                                                                  "storage.objects.delete"]  # fmt: skip


def test_no_billing_permission_and_nothing_that_starts_deletes_or_creates_an_instance() -> None:
    run = recorded()
    perms = [p for b in _held(run) for p in _permissions(run, b["role"])]
    assert not [p for p in perms if p.startswith("billing.") or ".billing" in p]
    assert not {"compute.instances.delete", "compute.instances.start", "compute.instances.insert",
                "compute.instances.resume", "compute.instances.setMetadata"} & set(perms)  # fmt: skip
    assert not [b for b in _held(run) if b["role"] in {"roles/owner", "roles/editor"} or "admin" in b["role"].lower()]
    assert not [r for r in run if r.type.startswith("gcp:billing/") and r.type != "gcp:billing/budget:Budget"]


def test_the_object_grant_names_exactly_the_control_object() -> None:
    (grant,) = [b for b in _held(recorded()) if b.get("bucket") == CONTROL]
    assert grant["condition"]["expression"] == (
        f'resource.name == "projects/_/buckets/{CONTROL}/objects/control/gcp-budget.json"'
    )
    assert CONTROL_OBJECT == core.CONTROL_OBJECT == "control/gcp-budget.json"
    # The VM reads the control/ prefix (es-vm@'s viewer grant); only es-capper@ may write there.
    writers = [r.inputs["member"] for r in recorded().of("gcp:storage/bucketIAMMember:BucketIAMMember")
               if r.inputs["bucket"] == CONTROL and r.inputs["role"] != "roles/storage.objectViewer"]  # fmt: skip
    assert writers == [CAPPER]


def test_the_function_runs_as_es_capper_on_es_budget_topic() -> None:
    run = recorded()
    (fn,) = run.of("gcp:cloudfunctionsv2/function:Function")
    f = fn.inputs
    assert (f["name"], f["location"]) == ("es-capper", "us-central1")
    assert (f["buildConfig"]["runtime"], f["buildConfig"]["entryPoint"]) == ("python314", "es_capper")
    service, trigger = f["serviceConfig"], f["eventTrigger"]
    assert service["serviceAccountEmail"] == trigger["serviceAccountEmail"] == EMAIL
    (topic,) = run.of("gcp:pubsub/topic:Topic")
    assert topic.inputs["name"] == "es-budget-topic" and trigger["pubsubTopic"] == "es-budget-topic-id"
    assert trigger["eventType"] == "google.cloud.pubsub.topic.v1.messagePublished"
    assert trigger["retryPolicy"] == "RETRY_POLICY_RETRY"
    assert (service["maxInstanceCount"], service["ingressSettings"]) == (1, "ALLOW_INTERNAL_ONLY")
    assert service["environmentVariables"] == {
        "ES_CAPPER_PROJECT": "es-mock-project", "ES_CAPPER_ZONE": "us-central1-a", "ES_CAPPER_INSTANCE": "es-vm",
        "ES_CAPPER_BUCKET": CONTROL, "ES_CAPPER_STOP_RATIO": str(load_quotas().budgets["capper_stop_ratio"]),
    }  # fmt: skip
    assert set(service["environmentVariables"]) == set(core.ENV)


def _archive(run: Recorded) -> tuple[str, dict[str, str]]:
    (obj,) = run.of("gcp:storage/bucketObject:BucketObject")
    source = obj.inputs["source"]
    assert isinstance(source, pulumi.AssetArchive)
    assets = {name: asset.text for name, asset in source.assets.items() if isinstance(asset, pulumi.StringAsset)}
    assert len(assets) == len(source.assets)
    return obj.inputs["name"], assets


def test_the_source_archive_is_the_function_es_clock_and_a_locked_requirements_file() -> None:
    run = recorded()
    (obj,) = run.of("gcp:storage/bucketObject:BucketObject")
    (fn,) = run.of("gcp:cloudfunctionsv2/function:Function")
    assert fn.inputs["buildConfig"]["source"]["storageSource"] == {"bucket": "es-mock-project-es-source",
                                                                   "object": obj.inputs["name"]}  # fmt: skip
    name, files = _archive(run)
    assert re.fullmatch(r"es-capper-[0-9a-f]{16}\.zip", name)
    assert set(files) == {"main.py", "es_capper/__init__.py", "es_capper/core.py", "es_capper/gcp.py",
                          "es/__init__.py", "es/clock.py", "requirements.txt"}  # fmt: skip
    assert files["es/clock.py"] == (REPO_ROOT / "es" / "clock.py").read_text(encoding="utf-8")
    assert files["main.py"] == (REPO_ROOT / "ops" / "capper" / "main.py").read_text(encoding="utf-8")
    # The archive zips (Pulumi builds it from the same assets at `pulumi up`).
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
    assert zipfile.ZipFile(buffer).testzip() is None


def test_the_requirements_pin_the_framework_closure_to_the_lock_with_its_hashes() -> None:
    lock = {p["name"]: p for p in tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]}
    text = requirements()
    entries: dict[str, tuple[str, set[str]]] = {}
    for entry in re.split(r"\n(?=\S)", text.strip()):
        if entry.startswith("#"):
            continue
        head, *hashes = entry.split(" \\\n")
        name, version = head.split("==")
        entries[name] = (version, {h.strip().removeprefix("--hash=") for h in hashes})
    pins = {name: version for name, (version, _) in entries.items()}
    assert pins["functions-framework"] == "3.10.2" == lock["functions-framework"]["version"]
    assert {"flask", "cloudevents", "gunicorn", "werkzeug", "watchdog"} <= set(pins)
    for name, (version, hashes) in entries.items():
        assert lock[name]["version"] == version
        recorded_hashes = {d["hash"] for d in [lock[name].get("sdist"), *lock[name].get("wheels", [])] if d}
        assert hashes == recorded_hashes and all(h.startswith("sha256:") for h in hashes)
    # Every dependency of a pinned package is pinned too (pip's hash-checking mode installs nothing unlisted).
    for name in pins:
        for dep in lock[name].get("dependencies", []):
            if "marker" not in dep or "win32" not in dep["marker"]:
                assert dep["name"] in pins, (name, dep)


FRAMEWORK_ONLY = """
version = 1

[[package]]
name = "functions-framework"
version = "1"
"""


@pytest.mark.parametrize(
    ("lock", "refusal"),
    [
        (FRAMEWORK_ONLY + 'dependencies = [{ name = "uvicorn", extra = ["standard"] }]\n', "extra"),
        (FRAMEWORK_ONLY.replace("version = 1", "version = 2", 1), "uv.lock version 2"),
        (FRAMEWORK_ONLY + '\n[[package]]\nname = "functions-framework"\nversion = "2"\n', "more than one"),
    ],
    ids=["an extra", "another lock format", "a forked package"],
)
def test_a_lock_the_reader_cannot_follow_exactly_is_refused(lock: str, refusal: str) -> None:
    assert requirements(FRAMEWORK_ONLY).splitlines()[1:] == ["functions-framework==1"]
    with pytest.raises(ValueError, match=refusal):
        requirements(lock)


def test_a_changed_source_file_changes_the_object_name(monkeypatch: pytest.MonkeyPatch) -> None:
    before, _ = _archive(recorded())
    files = source_files()
    program = sys.modules["es_infra.capper"]  # the package's `capper` is the function, as `budget` is
    changed = {**files, "es_capper/core.py": files["es_capper/core.py"] + b"#"}
    monkeypatch.setattr(program, "source_files", lambda: changed)
    after, _ = _archive(run_program())
    assert after != before


def test_the_live_capper_test_target_is_the_drill_vm_only_by_stack_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warned: list[str] = []
    monkeypatch.setattr(pulumi.log, "warn", lambda message, *a, **k: warned.append(message))
    run_program()
    assert warned == []
    drill = run_program(settings_from({**STACK_CONFIG, "capperInstance": "es-drill"}.get))
    assert warned == [DRILL_TARGET_WARNING]  # every `pulumi up` says the backstop points at the drill VM
    (fn,) = drill.of("gcp:cloudfunctionsv2/function:Function")
    assert fn.inputs["serviceConfig"]["environmentVariables"]["ES_CAPPER_INSTANCE"] == "es-drill"
    with pytest.raises(SettingsError, match="es-infra:capperInstance"):
        settings_from({**STACK_CONFIG, "capperInstance": "es-db"}.get)
    assert settings_from(STACK_CONFIG.get).capper_instance == "es-vm"
