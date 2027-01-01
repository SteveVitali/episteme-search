"""The program's inputs: the operator's stack configuration, and the budget from ``config/quotas.toml``.

No value below is committed. The operator sets each key once in the stack file the repository ignores
(``ops/infra/Pulumi.<stack>.yaml``), e.g. ``pulumi config set es-infra:project <project id>``:

============================  ==============================================================================
``es-infra:project``          the project id of HUMAN-H8 (Part 09 §9.1: a new project on Episteme's billing account)
``es-infra:region``           ``us-central1``, the only region accepted (§9.1 "Location")
``es-infra:zone``             one zone of that region
``es-infra:billingAccount``   the billing account id the budget belongs to (§9.2)
``es-infra:githubRepository`` ``<owner>/<name>`` of the repository, for the ``workflow_ref`` claims (§9.9)
``es-infra:githubRepositoryId``, ``es-infra:githubOwnerId``, ``es-infra:operatorGithubId``
                              the numeric ids the federation conditions compare (§9.9 "Credentials")
``es-infra:alertEmail``       the alert role address of HUMAN-H12 (Part 09 §9.11, Q-47): the channel of A1 to A10
``es-infra:alertMobileChannel`` optional: the Cloud Monitoring app's channel that the operator registered from the
                              app (H12), ``projects/<id>/notificationChannels/<n>``; every policy notifies it too
``es-infra:capperInstance``   optional: the VM ``es-capper`` may stop, ``es-vm`` (the default) or ``es-drill``,
                              the latter only for the live capper test of §9.13 (M4c.10; ADR-072)
============================  ==============================================================================

The state backend is a versioned bucket the operator creates before the first ``pulumi up`` (§9.1 "IaC"); the
program never holds its credentials, and Pulumi runs under the operator's own login (§9.1 "Who runs it"). RB-1 step 1
gives the first run: the backend, the empty ``PULUMI_CONFIG_PASSPHRASE`` (the stack holds no secret), the APIs
enabled by hand and the project's import.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from es.config.quotas import load_quotas

__all__ = ["CAPPER_TARGETS", "CONFIG_KEYS", "LABELS", "REGION", "Settings", "SettingsError", "settings_from"]

CONFIG_KEYS = (
    "project", "region", "zone", "billingAccount",
    "githubRepository", "githubRepositoryId", "githubOwnerId", "operatorGithubId", "alertEmail",
)  # fmt: skip
LABELS = {"app": "episteme-search", "cost-line": "search"}  # §9.1 "Project"
REGION = "us-central1"  # §9.1 "Location": one region, one zone in it; the stack names it, the program checks it
CAPPER_TARGETS = ("es-vm", "es-drill")  # §9.2's VM; §9.10's drill VM, the live capper test's target (§9.13)

_PROJECT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_BILLING = re.compile(r"[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}")
_NUMERIC = re.compile(r"[1-9][0-9]*")
_REPOSITORY = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
_EMAIL = re.compile(r"[^@\s]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_CHANNEL = re.compile(r"projects/[a-z][a-z0-9-]{4,28}[a-z0-9]/notificationChannels/[0-9]+")


class SettingsError(ValueError):
    """A stack configuration value is missing or malformed. The message names the key, never the value."""


@dataclass(frozen=True)
class Settings:
    project: str
    region: str
    zone: str
    billing_account: str
    github_repository: str
    github_repository_id: str
    github_owner_id: str
    operator_github_id: str
    gcp_budget_usd: int  # Part 10 §10.5, from config/quotas.toml [budgets] gcp_budget
    capper_stop_ratio: str  # [budgets] capper_stop_ratio as written there, e.g. "1.2" (§9.2's stop at 120%)
    alert_email: str  # HUMAN-H12's role address; stack configuration only (I-8)
    capper_instance: str = CAPPER_TARGETS[0]
    alert_mobile_channel: str | None = None

    @property
    def registry(self) -> str:
        """The image path prefix of the project's ``es`` repository (§9.9 "Build")."""
        return f"{self.region}-docker.pkg.dev/{self.project}/es"

    def bucket(self, role: str) -> str:
        """``<project>-es-<role>`` (§9.1, §9.10)."""
        return f"{self.project}-es-{role}"


def settings_from(get: Callable[[str], str | None]) -> Settings:
    """Build the settings from a reader of the stack configuration (``pulumi.Config().get``, or a dict's ``get``)."""
    raw: dict[str, str] = {}
    for key in CONFIG_KEYS:
        value = (get(key) or "").strip()
        if not value:
            raise SettingsError(f"es-infra:{key} is not set (pulumi config set es-infra:{key} …)")
        raw[key] = value
    checks = {
        "project": _PROJECT, "billingAccount": _BILLING, "githubRepository": _REPOSITORY,
        "githubRepositoryId": _NUMERIC, "githubOwnerId": _NUMERIC, "operatorGithubId": _NUMERIC, "alertEmail": _EMAIL,
    }  # fmt: skip
    for key, pattern in checks.items():
        if not pattern.fullmatch(raw[key]):
            raise SettingsError(f"es-infra:{key} is malformed")
    if raw["region"] != REGION:
        raise SettingsError(f'es-infra:region is not {REGION} (§9.1 "Location")')
    if not raw["zone"].startswith(raw["region"] + "-"):
        raise SettingsError("es-infra:zone is not a zone of es-infra:region (§9.1: one zone, everything in it)")
    capper_instance = (get("capperInstance") or CAPPER_TARGETS[0]).strip()
    if capper_instance not in CAPPER_TARGETS:
        raise SettingsError(f"es-infra:capperInstance is not one of {', '.join(CAPPER_TARGETS)}")
    mobile = (get("alertMobileChannel") or "").strip() or None
    if mobile is not None and not _CHANNEL.fullmatch(mobile):
        raise SettingsError("es-infra:alertMobileChannel is not projects/<id>/notificationChannels/<n>")
    budgets = load_quotas().budgets
    budget = budgets["gcp_budget"]
    if budget != int(budget):
        raise SettingsError("the budget amount gcp_budget is not whole dollars")
    stop_ratio = budgets["capper_stop_ratio"]
    if not stop_ratio > 1:
        raise SettingsError("the capper's stop ratio capper_stop_ratio is not above 1")
    return Settings(
        project=raw["project"],
        region=raw["region"],
        zone=raw["zone"],
        billing_account=raw["billingAccount"],
        github_repository=raw["githubRepository"],
        github_repository_id=raw["githubRepositoryId"],
        github_owner_id=raw["githubOwnerId"],
        operator_github_id=raw["operatorGithubId"],
        gcp_budget_usd=int(budget),
        capper_stop_ratio=str(stop_ratio),
        alert_email=raw["alertEmail"],
        capper_instance=capper_instance,
        alert_mobile_channel=mobile,
    )
