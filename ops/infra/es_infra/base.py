"""What every resource shares: the settings, the one provider and the enabled APIs (Part 09 §9.1)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import pulumi
import pulumi_gcp as gcp

from es_infra.settings import LABELS, Settings

__all__ = ["APIS", "Ctx", "new_ctx"]

# §9.1 "APIs", in its order.
APIS = (
    "compute", "iam", "iamcredentials", "iap", "oslogin", "sts", "secretmanager", "artifactregistry", "storage",
    "logging", "monitoring", "pubsub", "run", "cloudfunctions", "eventarc", "cloudbuild", "billingbudgets",
    "cloudresourcemanager",
)  # fmt: skip


@dataclass
class Ctx:
    settings: Settings
    provider: gcp.Provider
    project: gcp.organizations.Project
    services: list[gcp.projects.Service] = field(default_factory=list)

    def opts(self, *, depends_on: Sequence[pulumi.Resource] = (), **kwargs: object) -> pulumi.ResourceOptions:
        """Options for a resource of the project: the one provider, after every API is enabled."""
        return pulumi.ResourceOptions(
            provider=self.provider,
            depends_on=[*self.services, *depends_on],
            **kwargs,  # type: ignore[arg-type]
        )


def new_ctx(settings: Settings) -> Ctx:
    """The provider (labels on every resource that takes them), the project and its APIs.

    The project exists before the first run (HUMAN-H20, H8): the operator adopts it once with
    ``pulumi import gcp:organizations/project:Project es-project <project id> --protect --provider
    es-gcp=<provider urn>::<provider id>``, after the first ``pulumi up`` has put the provider ``es-gcp`` in state
    and stopped on the existing project (RB-1 step 1). The import names the explicit provider, which the program
    uses. ``PREVENT`` and ``protect`` keep the program from ever deleting it (a destroyed project takes the disks a
    restore needs, RB-7).
    """
    provider = gcp.Provider(
        "es-gcp",
        project=settings.project,
        region=settings.region,
        zone=settings.zone,
        default_labels=LABELS,
        add_pulumi_attribution_label=False,
        # The operator runs the program with user credentials (§9.1 "Who runs it"); the Billing Budgets API refuses
        # those unless requests name a quota project (pulumi-gcp's Budget documentation).
        billing_project=settings.project,
        user_project_override=True,
    )
    project = gcp.organizations.Project(
        "es-project",
        project_id=settings.project,
        name="episteme-search",
        billing_account=settings.billing_account,
        labels=LABELS,
        deletion_policy="PREVENT",
        # An adopted project keeps its parent and creation-time settings: the import must preview no change to them.
        opts=pulumi.ResourceOptions(
            provider=provider, protect=True, ignore_changes=["orgId", "folderId", "autoCreateNetwork"]
        ),
    )
    ctx = Ctx(settings, provider, project)
    ctx.services = [
        gcp.projects.Service(
            f"api-{api}",
            project=settings.project,
            service=f"{api}.googleapis.com",
            disable_on_destroy=False,
            opts=pulumi.ResourceOptions(provider=provider, depends_on=[project]),
        )
        for api in APIS
    ]
    return ctx
