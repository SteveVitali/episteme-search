"""Authentication, suspension and scopes: admission steps 4 to 7 (spec Part 08 §8.6; Part 01 §1.3.2 to §1.3.4;
REQ-B1-02, REQ-B1-03, REQ-B1-44).

| # | Step | Refusal | Database |
|---|---|---|---|
| 4 | ``Authorization: Bearer esk_…`` present; format, checksum | 401 ``unauthenticated``, ``invalid-credential`` | — |
| 5 | the key joined to its account: status, grace, expiry | 401 ``invalid-credential`` | 1 SELECT |
| 6 | the account suspended | 403 ``account-suspended`` | — |
| 7 | the entry's scope among the key's | 403 ``insufficient-scope`` with ``required_scope`` | — |

Every 401 carries ``WWW-Authenticate: Bearer realm="episteme-search"``. A public entry (EP-16, EP-17) skips all four
(the chain does); EP-18 resolves its scope per tool (M4a.5), so step 7 passes it. A database error in step 5 is the
chain's 503.

**The outcome.** Each request's ``ctx.extras["auth"]`` holds an ``AuthOutcome`` from step 4 on, refusals included:
whether a Bearer credential was presented, the SHA-256 of a well-formed key, the refusal slug and, once step 5
succeeds, the ``KeyRecord``. Later steps read it: M1.2b's failed-auth throttle counts a 401 with a credential and its
exemption map keys on (address, key hash); M3.1 settles against the key and account.
"""

from __future__ import annotations

from dataclasses import dataclass

from es.api.problems import ProblemError
from es.api.registry import PER_TOOL_SCOPE
from es.clock import Clock
from es.shell.admission import AdmissionChain, AdmissionContext, Hook, Step
from es.shell.keys import KeyRecord, KeyStore, secret_sha256, well_formed

__all__ = ["AUTH", "WWW_AUTHENTICATE", "AuthOutcome", "bearer_token", "install_authentication", "outcome"]

AUTH = "auth"  # the ctx.extras key of the outcome
WWW_AUTHENTICATE = {"WWW-Authenticate": 'Bearer realm="episteme-search"'}


@dataclass
class AuthOutcome:
    """What authentication found for one request (read by later steps; never logged: the hash identifies a key)."""

    credential: bool = False  # an ``Authorization: Bearer`` header was presented
    key_hash: bytes | None = None  # SHA-256 of a well-formed key
    key: KeyRecord | None = None  # set when step 5 accepted the key
    refusal: str | None = None  # the slug of the refusal at steps 4 to 7

    @property
    def authenticated(self) -> bool:
        return self.key is not None and self.refusal is None


def outcome(ctx: AdmissionContext) -> AuthOutcome:
    """The request's outcome (created on first use)."""
    found = ctx.extras.get(AUTH)
    if not isinstance(found, AuthOutcome):
        found = ctx.extras[AUTH] = AuthOutcome()
    return found


def _refuse(result: AuthOutcome, slug: str, detail: str, **kwargs: object) -> ProblemError:
    result.refusal = slug
    headers = WWW_AUTHENTICATE if slug in ("unauthenticated", "invalid-credential") else None
    return ProblemError(slug, detail, headers=headers, **kwargs)  # type: ignore[arg-type]


def bearer_token(header: str | None) -> str | None:
    """The credential of a ``Bearer`` header (RFC 6750 §2.1; the scheme is case-insensitive), or ``None`` when the
    header is absent or names another scheme. An empty or space-holding credential comes back as given, to fail the
    format check."""
    if header is None:
        return None
    scheme, _, credential = header.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    return credential.strip(" ")


async def _bearer(ctx: AdmissionContext) -> None:
    """Step 4: a Bearer credential that is a well-formed key with a valid checksum; no database read."""
    result = outcome(ctx)
    token = bearer_token(ctx.headers.get("authorization"))
    if token is None:
        raise _refuse(result, "unauthenticated", "This endpoint needs an API key: Authorization: Bearer esk_….")
    result.credential = True
    if not well_formed(token):
        raise _refuse(result, "invalid-credential", "The API key is malformed or its checksum is wrong.")
    result.key_hash = secret_sha256(token)


def _key_step(store: KeyStore, clock: Clock) -> Hook:
    async def key(ctx: AdmissionContext) -> None:
        """Step 5: the one lookup; unknown, revoked, expired or past its grace is ``invalid-credential``."""
        result = outcome(ctx)
        if result.key_hash is None:  # step 4 refuses before this; a hook order change must not admit a request
            raise RuntimeError("step 5 ran without a well-formed key")
        record = await store.lookup(result.key_hash)
        if record is None or not record.usable_at(clock.now()):
            raise _refuse(result, "invalid-credential", "The API key is unknown, revoked or expired.")
        result.key = record

    return key


async def _suspended(ctx: AdmissionContext) -> None:
    """Step 6: a suspended account is refused on every authenticated endpoint."""
    result = outcome(ctx)
    if result.key is None:
        raise RuntimeError("step 6 ran without an authenticated key")
    if result.key.account_status == "suspended":
        raise _refuse(result, "account-suspended", "This account is suspended.")


async def _scope(ctx: AdmissionContext) -> None:
    """Step 7: the entry's scope among the key's (no wildcard; EP-18 checks per tool)."""
    result = outcome(ctx)
    entry = ctx.entry
    if result.key is None or entry is None:
        raise RuntimeError("step 7 ran without an authenticated key and a matched entry")
    if entry.endpoint_id in PER_TOOL_SCOPE:
        return
    if entry.scope is None:
        raise RuntimeError(f"{entry.ep_id} is authenticated but names no scope")
    if entry.scope.value not in result.key.scopes:
        raise _refuse(
            result,
            "insufficient-scope",
            f"This API key lacks the scope {entry.scope.value}.",
            extensions={"required_scope": entry.scope.value},
        )


def install_authentication(chain: AdmissionChain, store: KeyStore, clock: Clock) -> None:
    """Install steps 4 to 7 on ``chain``."""
    chain.install(Step.BEARER, _bearer)
    chain.install(Step.KEY, _key_step(store, clock))
    chain.install(Step.SUSPENDED, _suspended)
    chain.install(Step.SCOPE, _scope)
