"""The client inventory (M3.3 AC10, AC11; REQ-B2-27, REQ-D1-09, REQ-E1-06; spec Part 09 §9.7, Part 02 §2.10; I-16):
every outbound client the application has and the host it is pinned to.

A ticket that adds a client adds its row to ``CLIENTS`` (GitHub at M4b.1, Google at M4c.5a); the proxy's ACME egress
(M4c.4a) is Caddy's, ``test_the_proxy_s_only_egress_is_the_acme_directory``.
That GitHub gets no ``BODY`` or ``QUERY`` canary is the canary suite's console case (M4b.1); that Google gets none is
its safety-record case (M4c.5a; REQ-B2-27 and REQ-D1-09's Google row, found later). The
test fails on a pin or a client built anywhere the table does not name. The webhook client (M4a.3) is the one client
with no host pin: it reaches any host Part 07 §7.6's guard passes (§9.7), and is ``WEBHOOK``'s row. That the text
reaches only the clients that may carry it is ``tests/db/test_llm_call.py``'s and the canary matrix's."""

from __future__ import annotations

import ast
import asyncio
import subprocess
import sys
import tomllib
from pathlib import Path

import httpx2
import pytest

from es.config.secrets import SECRET_FILES
from es.config.settings import Settings
from es.llm.client import CLAUDE, claude_sdk
from es.sources.ccnews.client import CCNEWS_HOST
from es.vendors.factory import RealClientRefusedError
from es.vendors.github import GITHUB
from es.vendors.google import GOOGLE
from es.vendors.pinned import HostNotPinnedError, pinned_async_client_v2
from es.vendors.voyage import VOYAGE
from tests.lint.harness import imported_modules, iter_python_files
from tests.lint.vendors import GUARDED_MODULE, check_host_binding
from tests.support.pins import REPO_ROOT

# module that builds the client -> (its pin's name, its hosts)
CLIENTS = {
    "es/llm/client.py": ("claude", {"api.anthropic.com"}),
    "es/llm/evaluation.py": ("claude", {"api.anthropic.com"}),  # eval/ only, with evaluation's key (M3.8)
    "es/vendors/voyage.py": ("voyage", {"api.voyageai.com"}),
    "es/sources/ccnews/client.py": ("ccnews", {"data.commoncrawl.org"}),
    "es/vendors/github.py": ("github", {"github.com", "api.github.com"}),  # M4b.1: sign-in (identity calls only)
    "es/vendors/google.py": ("google", {"storage.googleapis.com"}),  # M4c.5a: safety records (§9.7: *.googleapis.com)
}
# The webhook client (Part 09 §9.7: "any host that passes Part 07 §7.6"; M4a.3): it builds an httpx transport itself.
WEBHOOK = {GUARDED_MODULE: ("webhook", "§7.6")}
# The pattern's own modules, which name no host.
PATTERN = {"es/vendors/pinned.py", "es/vendors/client.py"}
BUILDERS = {"pinned_client", "pinned_async_client", "pinned_async_client_v2", "build_vendor_http"}
# Vendors of logs, traces, analytics and error reports (Part 02 §2.10: none is configured).
TELEMETRY = (
    "sentry_sdk", "datadog", "ddtrace", "newrelic", "opentelemetry", "honeycomb", "posthog", "segment", "mixpanel",
    "langsmith", "langfuse", "logfire", "rollbar", "bugsnag", "google.cloud.logging",
)  # fmt: skip
SETTINGS = Settings("postgresql://es_owner@127.0.0.1/es", mode="production")


def _calls(path: Path) -> set[str]:
    """The names of the functions and constructors ``path`` calls, ``HostPin.https`` as ``https``."""
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            func = node.func
            names.add(func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else "")
    return names


def test_every_outbound_client_is_in_the_inventory() -> None:
    found = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in iter_python_files(REPO_ROOT, "es")
        if _calls(path) & (BUILDERS | {"HostPin", "https"})
    }
    assert found - PATTERN == set(CLIENTS)


def test_the_webhook_client_is_the_guarded_client_and_builds_only_its_transport() -> None:
    """The one module past the pin builds one ``httpx.AsyncHTTPTransport``, in the send that its guard pinned, and no
    client, sender or second stack (the ``host-binding`` row holds it to that)."""
    builds = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in iter_python_files(REPO_ROOT, "es")
        if "AsyncHTTPTransport" in _calls(path) or "HTTPTransport" in _calls(path)
    }
    assert builds - {"es/vendors/pinned.py"} == set(WEBHOOK)
    assert check_host_binding(REPO_ROOT) == []
    tree = ast.parse((REPO_ROOT / GUARDED_MODULE).read_text(encoding="utf-8"))
    sends = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "send"]
    called = {c.func.id for n in sends for c in ast.walk(n) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
    assert {"parse_target", "pin"} <= called  # every send runs §7.6's static rules and its one resolution
    transports = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("Transport")]
    assert len(transports) == 1  # one transport, built with exactly §7.6's settings
    settings = {k.arg: ast.unparse(k.value) for k in transports[0].keywords}
    assert settings == {
        "verify": "self._tls",
        "trust_env": "False",
        "http1": "True",
        "http2": "False",
        "retries": "0",
        "limits": "httpx.Limits(max_connections=1, max_keepalive_connections=0)",
    }  # so no proxy, mount, socket option, local address or keep-alive
    assert not transports[0].args


def test_each_client_is_pinned_to_its_one_host() -> None:
    pins = {"claude": CLAUDE.pin, "voyage": VOYAGE.pin, "github": GITHUB.pin, "google": GOOGLE}
    for name, hosts in CLIENTS.values():
        if name == "ccnews":  # its pin is built from the settings (test mode's loopback); the host is the constant
            assert {CCNEWS_HOST} == hosts
        else:
            assert pins[name].describe() == ", ".join(sorted(f"https://{host}:443" for host in hosts))
    assert (CLAUDE.service, CLAUDE.secret) == ("claude", "es-anthropic")
    assert SECRET_FILES["es-anthropic"].consumers == ("api",)
    assert (GITHUB.service, GITHUB.secret) == ("github", "es-github-oauth")  # M4b.1
    assert SECRET_FILES["es-github-oauth"].consumers == ("api",)
    assert all(h.endswith(".googleapis.com") for h in CLIENTS["es/vendors/google.py"][1])  # §9.7's Google row


@pytest.mark.parametrize("url", ["https://example.org/v1/messages", "http://api.anthropic.com/v1/messages"])
def test_the_claude_client_refuses_another_origin_before_sending(url: str) -> None:
    sent: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(str(request.url))
        return httpx2.Response(200)

    async def body() -> None:
        async with pinned_async_client_v2(CLAUDE.pin, inner=httpx2.MockTransport(answer)) as http:
            with pytest.raises(HostNotPinnedError):
                await http.post(url, json={"text": "canary"})
            assert (await http.get("https://api.anthropic.com/")).status_code == 200
        for refused in ("transport", "proxy", "verify"):
            with pytest.raises(TypeError, match="sets its own"):
                pinned_async_client_v2(CLAUDE.pin, **{refused: None})

    asyncio.run(body())
    assert sent == ["https://api.anthropic.com/"]


def test_no_logging_tracing_or_analytics_vendor_is_configured() -> None:
    for path in iter_python_files(REPO_ROOT, "es"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        used = {m for _, m in imported_modules(tree) if any(m == t or m.startswith(t + ".") for t in TELEMETRY)}
        assert not used, path
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    names = {d.split("==")[0].split("[")[0].replace("-", "_") for d in project["dependencies"]}
    assert not names & {t.replace(".", "_") for t in TELEMETRY}


def test_the_worker_loads_no_claude_sdk() -> None:
    """The sweep runs in the worker, which calls no model: its registry does not import the SDK (62 MB, 3 s)."""
    probe = "import sys, es.worker.kinds; sys.exit('anthropic' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", probe], cwd=REPO_ROOT, check=False).returncode == 0


def test_no_real_claude_client_exists_in_a_test(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """AC11: ``ES_MODE=test`` refuses it for production settings too; outside test mode it needs its secret file. The
    client then built ignores the SDK's environment variables and its retries are off."""
    with pytest.raises(RealClientRefusedError, match="ES_MODE=test"):
        claude_sdk(SETTINGS)
    monkeypatch.setenv("ES_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("ES_MODE", "drill")
    with pytest.raises(RealClientRefusedError, match="ES_MODE=drill"):
        claude_sdk(SETTINGS)
    monkeypatch.setenv("ES_MODE", "production")
    with pytest.raises(RealClientRefusedError, match="secret file"):
        claude_sdk(SETTINGS)
    (tmp_path / "es-anthropic").write_text("synthetic-not-a-key\n")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.org")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic-other")
    sdk = claude_sdk(SETTINGS)  # built, never used: no socket opens
    assert str(sdk.base_url) == "https://api.anthropic.com" and sdk.api_key == "synthetic-not-a-key"
    assert sdk.max_retries == 0 and sdk.auth_token is None
    asyncio.run(sdk.close())


# The proxy's one outbound client (Part 09 §9.7's last row, "the ACME directory host"; REQ-B2-27 and REQ-D1-09's proxy
# row, found later and discharged by M4c.4a). It is Caddy's, configured in ops/Caddyfile, not an application client.
PROXY_ACME_HOSTS = {"acme-v02.api.letsencrypt.org", "acme-staging-v02.api.letsencrypt.org"}


def test_the_proxy_s_only_egress_is_the_acme_directory() -> None:
    """Under ``tls internal`` (tests) it reaches no CA; in production its one issuer is a Let's Encrypt directory,
    staging until the operator switches ``ES_ACME_DIR``; its only upstream is ``api`` on the private network; and the
    configuration holds no other module that dials out (no DNS provider, storage, forward-auth or second issuer)."""
    import json
    import urllib.parse

    from tests.support.loader import load_script

    assert load_script("ops/ci/caddy_lint.py").ACME_HOSTS == PROXY_ACME_HOSTS
    for issuer in ("acme", "internal"):
        config = json.loads((REPO_ROOT / f"tests/fixtures/caddy/adapt-{issuer}.json").read_text(encoding="utf-8"))
        issuers = config["apps"]["tls"]["automation"]["policies"][0]["issuers"]
        if issuer == "internal":
            assert issuers == [{"module": "internal"}]
        else:
            assert [urllib.parse.urlsplit(i["ca"]).hostname for i in issuers] == [
                "acme-staging-v02.api.letsencrypt.org"
            ]
        text = json.dumps(config)
        assert '"dial": "api:8000"' in text and text.count('"dial"') == 1
        for module in ("dns", "storage", "forward_auth", "ech", "permission", "ask"):
            assert f'"{module}"' not in text, module
    compose = (REPO_ROOT / "compose.prod.yaml").read_text(encoding="utf-8")
    default = compose.split("ES_ACME_DIR: ${ES_ACME_DIR:-", 1)[1].split("}", 1)[0]
    assert urllib.parse.urlsplit(default).hostname in PROXY_ACME_HOSTS
