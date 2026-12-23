"""The Pulumi mock harness of spec Part 11 §11.4.5 ("Clock; GCP": Pulumi mocks): run ``ops/infra``'s program with
no engine, no provider plugin, no credential and no network, and record every resource it registers.

``run_program(settings)`` sets Pulumi's mocks, builds the program inside ``run_pulumi_func`` (so every output
resolves and every registration completes) and returns the registrations, each with its type token, logical name
and the inputs the engine would have received, every output already resolved. The mocks answer with the inputs plus
the few outputs GCP computes that the program reads (a service account's email, a project's number, a pool's name).

Python 3.14 has no implicit event loop, and Pulumi's mock monitor registers on executor threads that ask for one,
so the harness gives each thread a loop of its own and closes them all after the run.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import pulumi
from es_infra import build
from es_infra.settings import Settings, settings_from
from pulumi.runtime.stack import run_pulumi_func

__all__ = ["PROJECT_NUMBER", "STACK_CONFIG", "Recorded", "Resource", "recorded", "run_program", "test_settings"]

PROJECT_NUMBER = "100000000001"  # synthetic
# Synthetic stack configuration: no real project, billing account or GitHub id (I-8, K13).
STACK_CONFIG = {
    "project": "es-mock-project",
    "region": "us-central1",
    "zone": "us-central1-a",
    "billingAccount": "000000-AAAAAA-000000",
    "githubRepository": "example-owner/episteme-search",
    "githubRepositoryId": "1000001",
    "githubOwnerId": "1000002",
    "operatorGithubId": "1000003",
    "alertEmail": "alerts@example.invalid",
}


def test_settings() -> Settings:
    return settings_from(STACK_CONFIG.get)


test_settings.__test__ = False  # type: ignore[attr-defined]  # a helper, not a pytest test


@dataclass(frozen=True)
class Resource:
    type: str
    name: str
    inputs: dict[str, Any]


@dataclass(frozen=True)
class Recorded:
    resources: list[Resource]

    def of(self, token: str) -> list[Resource]:
        return [r for r in self.resources if r.type == token]

    def one(self, token: str, name: str) -> Resource:
        found = [r for r in self.of(token) if r.name == name]
        assert len(found) == 1, f"{token} {name}: {len(found)} registrations"
        return found[0]

    def __iter__(self) -> Iterator[Resource]:
        return iter(self.resources)


class _Mocks(pulumi.runtime.Mocks):
    def __init__(self) -> None:
        self.registered: list[Resource] = []

    def new_resource(self, args: pulumi.runtime.MockResourceArgs) -> tuple[str, dict[str, Any]]:
        self.registered.append(Resource(args.typ, args.name, dict(args.inputs)))
        state = dict(args.inputs)
        state.setdefault("name", args.name)
        if args.typ == "gcp:serviceaccount/account:Account":
            state["email"] = f"{args.inputs['accountId']}@{args.inputs['project']}.iam.gserviceaccount.com"
            state["name"] = f"projects/{args.inputs['project']}/serviceAccounts/{state['email']}"
            state["uniqueId"] = str(100000000000000000000 + len(self.registered))  # 21 digits, as GCP gives
        elif args.typ == "gcp:organizations/project:Project":
            state["number"] = PROJECT_NUMBER
        elif args.typ == "gcp:iam/workloadIdentityPool:WorkloadIdentityPool":
            pool = args.inputs["workloadIdentityPoolId"]
            state["name"] = f"projects/{PROJECT_NUMBER}/locations/global/workloadIdentityPools/{pool}"
        elif args.typ == "gcp:projects/iAMCustomRole:IAMCustomRole":
            state["name"] = f"projects/{args.inputs['project']}/roles/{args.inputs['roleId']}"
        elif args.typ == "gcp:monitoring/uptimeCheckConfig:UptimeCheckConfig":
            state["uptimeCheckId"] = f"{args.name}-check"
        elif args.typ == "gcp:compute/address:Address":
            state["address"] = "192.0.2.10"  # TEST-NET-1
        state.setdefault("selfLink", f"mock://{args.typ}/{args.name}")
        return f"{args.name}-id", state

    def call(self, args: pulumi.runtime.MockCallArgs) -> tuple[dict[Any, Any], list[tuple[str, str]] | None]:
        raise AssertionError(f"the program made a provider call ({args.token}); it must read nothing from GCP")


def run_program(settings: Settings | None = None) -> Recorded:
    """Run the program once under the mocks and return what it registered (providers and the stack included)."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    thread_loops: list[asyncio.AbstractEventLoop] = []

    def thread_loop() -> None:
        own = asyncio.new_event_loop()
        asyncio.set_event_loop(own)
        thread_loops.append(own)

    loop.set_default_executor(ThreadPoolExecutor(max_workers=4, initializer=thread_loop))
    mocks = _Mocks()
    try:
        pulumi.runtime.set_mocks(mocks, project="es-infra", stack="mock", preview=False)
        resolved = settings or test_settings()

        def program() -> None:
            build(resolved)

        loop.run_until_complete(run_pulumi_func(program))
    finally:
        loop.run_until_complete(loop.shutdown_default_executor())
        for own in thread_loops:
            own.close()
        asyncio.set_event_loop(None)
        loop.close()
    return Recorded(mocks.registered)


@functools.cache
def recorded() -> Recorded:
    """One run of the program with the synthetic stack configuration, shared by a test process's modules."""
    return run_program()
