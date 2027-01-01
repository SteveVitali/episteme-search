"""The Pulumi (Python) program of Part 09: the GCP footprint of one project, one VM (REQ-D1-01).

``build(settings)`` declares every resource; ``ops/infra/__main__.py`` calls it with the operator's stack
configuration. CI never runs it against a cloud: the mock suite (``tests/unit/test_infra_*.py``, through
``tests/support/infra.py``) records every resource the program registers and asserts its inputs (Part 11 §11.4.5).

Modules: ``settings`` (the stack configuration keys), ``base`` (the provider, the project, its APIs),
``network`` (VPC, subnet, address, the GCP firewall), ``compute`` (VM, disks, snapshot schedule, recycle bin),
``storage`` (buckets, the ``es`` repository, the secrets), ``iam`` (identities, grants, federation) and
``budget`` (budget and topic), ``capper`` (``es-capper`` on that topic, its identity and grants; M4c.2) and
``observability`` (the ``_Default`` retention and the uptime check; M4c.3a) and ``alerts`` (the alert channel and
policies A1 to A10; M4c.3b, and the log match split into A2 and A7 to A10 by M4c.7y).
"""

from __future__ import annotations

from dataclasses import dataclass

import pulumi

from es_infra.alerts import alerts
from es_infra.base import Ctx, new_ctx
from es_infra.budget import budget
from es_infra.capper import capper
from es_infra.compute import Vm, vm
from es_infra.iam import Accounts, accounts, grants, os_login_name
from es_infra.network import Network, network
from es_infra.observability import observability
from es_infra.settings import Settings
from es_infra.storage import Storage, storage

__all__ = ["Footprint", "build"]


@dataclass(frozen=True)
class Footprint:
    ctx: Ctx
    network: Network
    accounts: Accounts
    vm: Vm
    storage: Storage


def build(settings: Settings) -> Footprint:
    ctx = new_ctx(settings)
    net = network(ctx)
    who = accounts(ctx)
    machine = vm(ctx, net, who.vm)
    store = storage(ctx)
    grants(ctx, who, machine, store)
    capper(ctx, budget(ctx), store)
    alerts(ctx, observability(ctx))
    pulumi.export("address", net.address.address)
    pulumi.export("registry", settings.registry)
    pulumi.export("deployerLogin", who.deployer.unique_id.apply(os_login_name))  # /etc/es/deployer (RB-10)
    return Footprint(ctx, net, who, machine, store)
