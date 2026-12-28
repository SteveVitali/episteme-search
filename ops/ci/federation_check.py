#!/usr/bin/env python3
"""The federation negative case, live (spec Part 09 §9.9 "Credentials"; REQ-D1-17's "a run of another workflow,
another event, another branch ... get no token"; M4c.10, ADR-086).

A run of ``live-checks.yml`` is another workflow than ``images.yml`` and ``deploy.yml``: on a pull request it is also
another event (``pull_request``) and another ref (``refs/pull/<n>/merge``). It asks GitHub for its OIDC token with
each pool's audience and offers it to Google's Security Token Service, exactly as ``google-github-actions/auth`` does
first. Google must refuse every pool: the attribute condition compares the claims by value (§9.9's table). The
script never asks for a service account's token, so even a wrong grant reaches no resource; it prints no token and no
account id, only the compared claims that name no one (ref, event, workflow) and Google's answer.

    python3 ops/ci/federation_check.py --project-number N --pool es-github-deployer --pool es-github-ci

exit 0 when every pool refuses, 1 when any grants (the condition is wrong: stop deploys, RB-6), 2 when an answer is
neither (a network or Google error: nothing is proven). Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any

STS = "https://sts.googleapis.com/v1/token"
SHOWN_CLAIMS = ("ref", "event_name", "workflow_ref")  # never the numeric ids: they name the repository's owner
REFUSALS = frozenset({"unauthorized_client", "invalid_grant", "access_denied", "invalid_request"})

type Post = Callable[[str, dict[str, str]], tuple[int, bytes]]
type Get = Callable[[str, str], bytes]


def provider(project_number: str, pool: str) -> str:
    return f"projects/{project_number}/locations/global/workloadIdentityPools/{pool}/providers/github"


def claims(jwt: str) -> dict[str, Any]:
    """The token's payload, unverified: it is read for the log line, never trusted for a decision."""
    payload = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))  # type: ignore[no-any-return]


def verdict(status: int, body: bytes) -> tuple[str, str]:
    """``refused``, ``granted`` or ``inconclusive``, with Google's error code and text (no token, ever)."""
    try:
        answer = json.loads(body)
    except ValueError:
        answer = {}
    if not isinstance(answer, dict):
        answer = {}
    if status == 200 and "access_token" in answer:
        return "granted", "STS returned a federated token"
    error = str(answer.get("error", ""))
    detail = f"{status} {error}: {answer.get('error_description', '')}".strip()
    if status in (400, 401, 403) and error in REFUSALS:
        return "refused", detail
    return "inconclusive", detail


def _post(url: str, form: dict[str, str]) -> tuple[int, bytes]:  # pragma: no cover - the network
    request = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:  # noqa: S310 - the fixed https STS URL
            return reply.status, reply.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _get(url: str, bearer: str) -> bytes:  # pragma: no cover - the network
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=20) as reply:  # noqa: S310 - GitHub's own request URL
        return reply.read()  # type: ignore[no-any-return]


def oidc_token(audience: str, env: dict[str, str], get: Get) -> str:
    url, bearer = env.get("ACTIONS_ID_TOKEN_REQUEST_URL"), env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url or not bearer:
        raise SystemExit("federation-check: no OIDC token for this run (id-token: write missing, or a fork)")
    return str(json.loads(get(f"{url}&audience={urllib.parse.quote(audience, safe='')}", bearer))["value"])


def check(pool: str, project_number: str, env: dict[str, str], get: Get, post: Post) -> str:
    name = provider(project_number, pool)
    jwt = oidc_token(f"https://iam.googleapis.com/{name}", env, get)
    shown = {k: claims(jwt).get(k) for k in SHOWN_CLAIMS}
    status, body = post(STS, {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "audience": f"//iam.googleapis.com/{name}",
        "scope": "https://www.googleapis.com/auth/cloud-platform",
        "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
        "subject_token": jwt,
    })  # fmt: skip
    result, detail = verdict(status, body)
    print(f"federation-check: {pool}: {result} ({detail}); claims {json.dumps(shown, sort_keys=True)}", flush=True)
    return result


def main(argv: Sequence[str] | None = None, *, env: dict[str, str] | None = None, get: Get = _get,
         post: Post = _post) -> int:  # fmt: skip
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project-number", required=True)
    parser.add_argument("--pool", action="append", required=True)
    args = parser.parse_args(argv)
    results = [check(pool, args.project_number, dict(os.environ) if env is None else env, get, post)
               for pool in args.pool]  # fmt: skip
    if "granted" in results:
        print("federation-check: a pool GRANTED a token to this run: the attribute condition is wrong", flush=True)
        return 1
    return 0 if all(r == "refused" for r in results) else 2


if __name__ == "__main__":
    sys.exit(main())
