"""The problem registry of Part 01 §1.7 and RFC 9457 rendering (REQ-B1-05, REQ-A3-20; invariant I-11).

Every non-2xx response the application makes is ``application/problem+json`` with ``type``, ``title``, ``status``,
``detail``, ``instance``, ``request_id`` and ``api_version`` plus the slug's extensions. A handler or an admission step
refuses by raising ``ProblemError``; the application renders it. ``detail`` is a server template: it never echoes a
secret, document text or query text. A slug is never renamed (the snapshot test of §11.5.1 row 5 fails on a rename or a
removal); the set is open, so a later ticket adds a slug by adding a row here and to the snapshot.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from es.api.wire import NEVER, USER, ServiceTime, open_set
from es.config.brand import BRAND, Brand

__all__ = [
    "PROBLEMS",
    "PROBLEM_MEDIA_TYPE",
    "PROBLEM_TYPE_PREFIX",
    "InvalidParam",
    "Problem",
    "ProblemError",
    "ProblemSpec",
    "invalid_request",
    "not_found",
    "render_problem",
]

PROBLEM_TYPE_PREFIX = BRAND.problem_type_base  # Appendix D.2 (config/brand.toml)
PROBLEM_MEDIA_TYPE = "application/problem+json"


@dataclass(frozen=True)
class ProblemSpec:
    """One row of §1.7: the slug's status, its title and the extension members it may carry."""

    slug: str
    status: int
    title: str
    extensions: frozenset[str] = frozenset()
    required: frozenset[str] = frozenset()


def _p(slug: str, status: int, title: str, *extensions: str) -> ProblemSpec:
    """A row; an extension marked ``?`` is optional (``quota`` is absent for a per-IP throttle), the rest required."""
    names = frozenset(e.rstrip("?") for e in extensions)
    return ProblemSpec(slug, status, title, names, frozenset(e for e in extensions if not e.endswith("?")))


# §1.7's table, in its order. `invalid-request` is also answered with 403 for plain HTTP and a disallowed MCP
# `Origin` (S-116); `status` here is the slug's usual status, and ProblemError may override it for that case only.
PROBLEMS: Mapping[str, ProblemSpec] = {
    p.slug: p
    for p in (
        _p("invalid-request", 400, "Invalid request", "invalid_params"),
        _p("invalid-cursor", 400, "Invalid cursor"),
        _p("unsupported-api-version", 400, "Unsupported API version", "supported_versions"),
        _p("unauthenticated", 401, "Authentication required"),
        _p("invalid-credential", 401, "Invalid credential"),
        _p("insufficient-scope", 403, "Insufficient scope", "required_scope"),
        _p("account-suspended", 403, "Account suspended"),
        _p("resource-limit-reached", 403, "Resource limit reached", "limit", "max"),
        _p("not-found", 404, "Not found"),
        _p("method-not-allowed", 405, "Method not allowed"),
        _p("not-acceptable", 406, "Not acceptable"),
        _p("idempotency-in-flight", 409, "Request in progress", "retry_after"),
        _p("summary-not-available", 409, "Summary not available", "reason"),
        _p("similar-not-available", 409, "Similar documents not available", "reason"),
        _p("api-version-retired", 410, "API version retired", "supported_versions"),
        _p("payload-too-large", 413, "Payload too large"),
        _p("unsupported-media-type", 415, "Unsupported media type"),
        _p(
            "idempotency-key-reuse",
            422,
            "Idempotency key reused",
        ),
        _p("rate-limited", 429, "Rate limited", "retry_after", "quota?"),
        _p("quota-exceeded", 429, "Usage quota exceeded", "retry_after", "quota", "quota_reset"),
        _p("internal", 500, "Internal error"),
        _p("contract-violation", 500, "Response withheld"),
        _p("llm-budget-exhausted", 503, "LLM budget exhausted", "retry_after", "quota_reset"),
        _p("service-unavailable", 503, "Service unavailable", "retry_after"),
    )
}

# §1.7: the slugs that may be answered with another status than their row's (S-116: `invalid-request` as 403).
_ALTERNATE_STATUS = {"invalid-request": frozenset({403})}


class InvalidParam(BaseModel):
    """One entry of ``invalid_params`` (§1.5.3): the parameter name or dotted body path, and why it failed. The name
    can be one the caller sent (an unknown parameter), so its class is ``user``; the reason is a server template."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(json_schema_extra=USER)
    reason: str = Field(json_schema_extra=NEVER)


# `reason` on `summary-not-available` (Part 06 §6.8, an open set) and `similar-not-available` (`no_embedding`).
_REASONS = ("ai_input_denied", "text_unavailable", "quality_gate_failed", "not_summarizable", "no_embedding")


def _no_null_default(schema: dict[str, Any]) -> None:
    """An extension member is absent or set, never null: its schema keeps no ``default: null``."""
    for member in schema.get("properties", {}).values():
        if member.get("default", ...) is None:
            del member["default"]


class Problem(BaseModel):
    """A problem document (RFC 9457, Part 01 §1.7): the seven members every problem carries, then the extension
    members, each present only on the slugs that name it. ``instance`` is the request path as the client sent it."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_no_null_default)

    type: str = Field(json_schema_extra=NEVER)
    title: str = Field(json_schema_extra=NEVER)
    status: int = Field(ge=400, le=599, json_schema_extra=NEVER)
    detail: str = Field(json_schema_extra=NEVER)
    instance: str = Field(json_schema_extra=USER)
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$", json_schema_extra=NEVER)
    api_version: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", json_schema_extra=NEVER)
    invalid_params: list[InvalidParam] | SkipJsonSchema[None] = Field(default=None, json_schema_extra=NEVER)
    supported_versions: list[str] | SkipJsonSchema[None] = Field(default=None, json_schema_extra=NEVER)
    required_scope: str | SkipJsonSchema[None] = Field(default=None, json_schema_extra=NEVER)
    limit: str | SkipJsonSchema[None] = Field(default=None, json_schema_extra=NEVER)
    max: int | SkipJsonSchema[None] = Field(default=None, ge=0, json_schema_extra=NEVER)
    retry_after: int | SkipJsonSchema[None] = Field(default=None, ge=0, json_schema_extra=NEVER)
    reason: Annotated[str, open_set(_REASONS)] | SkipJsonSchema[None] = Field(default=None, json_schema_extra=NEVER)
    quota: str | SkipJsonSchema[None] = Field(default=None, json_schema_extra=NEVER)
    quota_reset: ServiceTime | SkipJsonSchema[None] = Field(default=None, json_schema_extra=NEVER)


class ProblemError(Exception):
    """A refusal: rendered as the slug's problem document. ``headers`` adds response headers (``Allow``,
    ``Retry-After``). ``retry_after`` sets both the member and the header, which §1.7 requires to be equal."""

    def __init__(
        self,
        slug: str,
        detail: str,
        *,
        status: int | None = None,
        extensions: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        retry_after: int | None = None,
    ) -> None:
        spec = PROBLEMS.get(slug)
        if spec is None:
            raise ValueError(f"unknown problem slug {slug!r}")
        if status is not None and status != spec.status and status not in _ALTERNATE_STATUS.get(slug, ()):
            raise ValueError(f"{slug} is not answered with {status}")
        members = dict(extensions or {})
        out_headers = dict(headers or {})
        if retry_after is not None:
            if retry_after < 0:
                raise ValueError("retry_after is a non-negative number of seconds")
            members["retry_after"] = retry_after
            out_headers["Retry-After"] = str(retry_after)
        unknown = set(members) - spec.extensions
        if unknown:
            raise ValueError(f"{slug} carries no member {sorted(unknown)}")
        missing = spec.required - set(members)
        if missing:
            raise ValueError(f"{slug} requires {sorted(missing)}")
        super().__init__(f"{slug}: {detail}")
        self.spec = spec
        self.status = status if status is not None else spec.status
        self.detail = detail
        self.extensions = members
        self.headers = out_headers


def invalid_request(
    detail: str, params: list[InvalidParam] | None = None, *, status: int | None = None
) -> ProblemError:
    """400 ``invalid-request`` with ``invalid_params`` (may be empty)."""
    listed = [p.model_dump() for p in params or []]
    return ProblemError("invalid-request", detail, status=status, extensions={"invalid_params": listed})


def not_found() -> ProblemError:
    """404 ``not-found``: one answer for an unknown path and for §1.5.3's path ids, so nothing reveals existence."""
    return ProblemError("not-found", "No resource exists at this path.")


def render_problem(
    error: ProblemError, *, instance: str, request_id: str, api_version: str, brand: Brand = BRAND
) -> dict[str, Any]:
    """The problem document for ``error``; ``instance`` is the request path (never its query, which may hold query
    text); ``type`` is ``brand``'s problem-type base + the slug. Validated against the Problem schema, so a malformed
    render fails loudly in tests."""
    body: dict[str, Any] = {
        "type": brand.problem_type_base + error.spec.slug,
        "title": error.spec.title,
        "status": error.status,
        "detail": error.detail,
        "instance": instance,
        "request_id": request_id,
        "api_version": api_version,
        **error.extensions,
    }
    # Through the model, so each member takes its wire form (`quota_reset` as RFC 3339 `Z`); absent members stay absent.
    rendered: dict[str, Any] = Problem.model_validate(body).model_dump(mode="json", exclude_none=True)
    return rendered
