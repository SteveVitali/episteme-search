"""The federation negative-case script, offline (spec Part 09 §9.9; REQ-D1-17; M4c.10, ADR-086).

GitHub's token endpoint and Google's Security Token Service are stubs: the script must call each pool with that pool's
audience, read Google's refusal as a pass, a grant as a failure, anything else as unproven, and never print the token
or a numeric id. The live run is ``live-checks.yml`` on a pull request (M4c.10's record).
"""

from __future__ import annotations

import base64
import json

import pytest

from tests.support.loader import load_script

fc = load_script("ops/ci/federation_check.py")

ENV = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://gh.invalid/token?x=1", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req"}
REJECTED = "The given credential is rejected by the attribute condition."
REFUSED = (403, json.dumps({"error": "unauthorized_client", "error_description": REJECTED}))


def jwt(**claims: object) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{body}.sig"


TOKEN = jwt(ref="refs/pull/9/merge", event_name="pull_request", actor_id="4242", repository_id="77",
            workflow_ref="o/r/.github/workflows/live-checks.yml@refs/pull/9/merge")  # fmt: skip


class Recorder:
    def __init__(self, answer: tuple[int, str]) -> None:
        self.answer = answer
        self.audiences: list[str] = []
        self.forms: list[dict[str, str]] = []

    def get(self, url: str, bearer: str) -> bytes:
        assert bearer == "req"
        self.audiences.append(url.split("audience=", 1)[1])
        return json.dumps({"value": TOKEN}).encode()

    def post(self, url: str, form: dict[str, str]) -> tuple[int, bytes]:
        assert url == fc.STS
        self.forms.append(form)
        return self.answer[0], self.answer[1].encode()


def run(answer: tuple[int, str], *pools: str) -> tuple[int, Recorder]:
    rec = Recorder(answer)
    argv = ["--project-number", "123"] + [a for p in pools for a in ("--pool", p)]
    return fc.main(argv, env=ENV, get=rec.get, post=rec.post), rec


def test_every_pool_refusing_passes_and_each_pool_gets_its_own_audience(capsys: pytest.CaptureFixture[str]) -> None:
    code, rec = run(REFUSED, "es-github-deployer", "es-github-ci")
    assert code == 0
    assert rec.audiences == [
        "https%3A%2F%2Fiam.googleapis.com%2Fprojects%2F123%2Flocations%2Fglobal%2FworkloadIdentityPools%2F"
        f"{pool}%2Fproviders%2Fgithub"
        for pool in ("es-github-deployer", "es-github-ci")
    ]
    assert [f["audience"] for f in rec.forms] == [
        f"//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools/{p}/providers/github"
        for p in ("es-github-deployer", "es-github-ci")
    ]
    assert all(f["subject_token"] == TOKEN and "service_account" not in json.dumps(f) for f in rec.forms)
    out = capsys.readouterr().out
    assert out.count(": refused (403 unauthorized_client: The given credential is rejected") == 2
    assert TOKEN not in out and "4242" not in out and "77" not in out  # no token, no numeric id
    assert '"event_name": "pull_request"' in out


def test_a_grant_fails_the_run_and_the_token_is_not_printed(capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run((200, json.dumps({"access_token": "ya29.secret", "token_type": "Bearer"})), "es-github-deployer")
    out = capsys.readouterr().out
    assert code == 1 and "GRANTED" in out and "ya29.secret" not in out


@pytest.mark.parametrize("answer", [(500, "oops"), (503, json.dumps({"error": "backendError"})), (200, "{}"),
                                    (403, json.dumps(["not", "a", "dict"]))])  # fmt: skip
def test_an_answer_that_is_neither_proves_nothing(answer: tuple[int, str]) -> None:
    assert run(answer, "es-github-deployer")[0] == 2


def test_one_refusal_and_one_unproven_is_unproven() -> None:
    answers = iter([REFUSED, (502, "")])

    def post(url: str, form: dict[str, str]) -> tuple[int, bytes]:
        status, body = next(answers)
        return status, body.encode()

    argv = ["--project-number", "1", "--pool", "a", "--pool", "b"]
    assert fc.main(argv, env=ENV, get=Recorder(REFUSED).get, post=post) == 2


def test_a_run_without_an_oidc_token_stops_naming_why() -> None:
    rec = Recorder(REFUSED)
    with pytest.raises(SystemExit, match="no OIDC token"):
        fc.main(["--project-number", "1", "--pool", "a"], env={}, get=rec.get, post=rec.post)


def test_claims_reads_an_unpadded_payload() -> None:
    assert fc.claims(jwt(ref="refs/heads/main"))["ref"] == "refs/heads/main"
