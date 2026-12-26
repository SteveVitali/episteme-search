"""``es-probe`` on a fake network (Part 09 §9.9 "The probe"; REQ-D1-16; ADR-077): all nine checks pass on a good
reading, and each, seeded to fail, makes the run fail with that check's line; check 9's fallback while
``probe_api_key`` is absent; check 2's CA, told by the certificate's whole issuer (ADR-085) and expected by
``ES_ACME_DIR`` as Compose reads ``/etc/es/host.env``. The checks that run off the VM pass against the ``tls internal``
Compose stack (``tests/images/test_deploy_compose.py``); the rest are M4c.10's, on ``es-vm``.
"""

from __future__ import annotations

import json
import socket
import ssl
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from es_host import probe as probe_module
from es_host.probe import (
    CHECKS,
    CertInfo,
    Probe,
    Reply,
    StreamReading,
    SystemNet,
    acme_staging,
    issuer_ca,
    parse_x509,
    read_env_file,
)

from es.ops.probe_stream import PROBE_PATH

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
HOST = "search.example.test"
ADDRESS = "34.118.200.7"
RELEASE = "sha256:" + "a" * 64
KEY = b"probe-key"
API_KEY = b"esk_probe"
PROBLEM = "application/problem+json"
TYPES = "https://search.example.test/problems/"
# Issuers as openssl prints them (name, value). Let's Encrypt's current staging hierarchy carries the marker in CN only
# (the certificate HUMAN-H18 item 4 met); the older one in O and CN.
CURRENT_STAGING = (("countryName", "US"), ("organizationName", "Let's Encrypt"),
                   ("commonName", "(STAGING) Artificial Amaranth YE1"))  # fmt: skip
OLDER_STAGING = (("countryName", "US"), ("organizationName", "(STAGING) Let's Encrypt"),
                 ("commonName", "(STAGING) Ersatz Edamame E1"))  # fmt: skip
PRODUCTION = (("countryName", "US"), ("organizationName", "Let's Encrypt"), ("commonName", "YE1"))


def _cert(
    issuer: tuple[tuple[str, str], ...] = CURRENT_STAGING,
    san: tuple[str, ...] = (HOST,),
    left: timedelta = timedelta(60),
) -> CertInfo:
    return CertInfo(issuer, san, NOW + left)


@dataclass
class FakeNet:
    """A good reading of every check; a test changes one field to seed that check's failure."""

    a: list[str] = field(default_factory=lambda: [ADDRESS])
    aaaa: list[str] = field(default_factory=list)
    caa: list[str] = field(default_factory=lambda: ['0 issue "letsencrypt.org"', '0 issuewild ";"'])
    version: str = "TLSv1.3"
    cert: CertInfo = field(default_factory=_cert)
    wrong_sni_handshakes: bool = False
    verified: list[bool] = field(default_factory=list)
    port80: str = "refused"
    hsts: bool = True
    wrong_host_status: int = 421
    healthz: dict[str, Any] = field(default_factory=lambda: {"status": "ok", "release": RELEASE, "client_ip": ADDRESS})
    spoofed_client: str | None = None
    reading: StreamReading = field(default_factory=lambda: StreamReading(200, 100.2, 10.0, True))
    header_status: int = 431
    body_reply: Reply = field(
        default_factory=lambda: Reply(
            413, {"content-type": PROBLEM}, json.dumps({"type": TYPES + "payload-too-large"}).encode()
        )
    )
    mcp_status: dict[str | None, int] = field(default_factory=lambda: {"agent": 200, None: 200})
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)

    def dig(self, name: str, rtype: str) -> list[str]:
        assert name == HOST
        return {"A": self.a, "AAAA": self.aaaa, "CAA": self.caa}[rtype]

    def tls(self, sni: str, *, verify: bool) -> tuple[str, bytes]:
        self.verified.append(verify)
        if sni != HOST and not self.wrong_sni_handshakes:
            raise ssl.SSLError("tlsv1 alert internal error")
        return self.version, b"der"

    def x509(self, der: bytes) -> CertInfo:
        return self.cert

    def plain(self, port: int) -> str:
        assert port == 80
        return self.port80

    def request(self, method: str, path: str, headers: dict[str, str], body: bytes = b"") -> Reply:
        self.requests.append((method, path, headers))
        if path == "/healthz":
            if headers["Host"] != HOST:
                return Reply(self.wrong_host_status, {})
            if "X-Probe-Padding" in headers:
                return Reply(self.header_status, {})
            answer = dict(self.healthz)
            if "X-Forwarded-For" in headers:
                answer["client_ip"] = (
                    self.spoofed_client if self.spoofed_client is not None else answer.get("client_ip")
                )
            hsts = {"strict-transport-security": "max-age=15552000"} if self.hsts else {}
            return Reply(200, {"content-type": "application/json", **hsts}, json.dumps(answer).encode())
        if path == "/v1/monitors":
            assert len(body) > 17 * 1024 - 1
            return self.body_reply
        if path == "/v1/mcp":
            agent = "agent" if "User-Agent" in headers else None
            status = self.mcp_status[agent]
            if status == 401:
                return Reply(401, {"content-type": PROBLEM}, json.dumps({"type": TYPES + "unauthenticated"}).encode())
            return Reply(status, {"content-type": "application/json"}, b"{}")
        raise AssertionError(path)

    def stream(self, path: str, headers: dict[str, str], limit_s: float) -> StreamReading:
        assert path == PROBE_PATH and headers["Authorization"] == f"Bearer {KEY.decode()}" and limit_s > 100
        return self.reading

    def now(self) -> datetime:
        return NOW


_Net = FakeNet


def _probe(net: FakeNet, **kwargs: Any) -> tuple[Probe, list[str]]:
    lines: list[str] = []
    probe = Probe(net, HOST, ADDRESS, RELEASE, KEY, kwargs.pop("api_key", API_KEY), **kwargs)
    return probe, lines


def _run(net: FakeNet, checks: tuple[int, ...] = tuple(CHECKS), **kwargs: Any) -> tuple[bool, list[dict[str, Any]]]:
    probe, lines = _probe(net, **kwargs)
    ok = probe.run(checks, lines.append)
    return ok, [json.loads(line) for line in lines]


def test_the_stream_path_is_the_app_s() -> None:
    assert probe_module.STREAM_PATH == PROBE_PATH


def test_every_check_passes_on_a_good_reading_and_prints_one_line_each() -> None:
    ok, results = _run(_Net())
    assert ok and [r["check"] for r in results] == list(range(1, 10)) and all(r["pass"] for r in results)
    assert [r["name"] for r in results] == list(CHECKS.values())


SEEDS: dict[int, list[tuple[str, dict[str, Any]]]] = {
    1: [("a second A", {"a": [ADDRESS, "1.2.3.4"]}), ("another A", {"a": ["1.2.3.4"]}), ("an AAAA", {"aaaa": ["::1"]}),
        ("a missing CAA", {"caa": ['0 issue "letsencrypt.org"']}),
        ("another CA", {"caa": ['0 issue "pki.goog"', '0 issuewild ";"']})],
    2: [("TLS 1.1", {"version": "TLSv1.1"}),
        ("another issuer", {"cert": _cert((("organizationName", "Caddy"),))}),
        ("a second SAN", {"cert": _cert(san=(HOST, "x.test"))}),
        ("9 days left", {"cert": _cert(left=timedelta(days=9))}),
        ("no HSTS", {"hsts": False})],
    3: [("port 80 open", {"port80": "open:0 bytes"}), ("port 80 silent", {"port80": "timeout"})],
    4: [("a wrong SNI accepted", {"wrong_sni_handshakes": True}), ("a wrong Host served", {"wrong_host_status": 200})],
    5: [("another digest", {"healthz": {"status": "ok", "release": "sha256:" + "b" * 64, "client_ip": ADDRESS}}),
        ("the gate closed", {"healthz": {"status": 503, "detail": "gate closed"}})],
    6: [("a 16 s gap", {"reading": StreamReading(200, 100.5, 16.0, True)}),
        ("cut at 40 s", {"reading": StreamReading(200, 40.0, 10.0, False)}),
        ("a 404", {"reading": StreamReading(404, 0.1, 0.0, False)})],
    7: [("the spoofed value", {"spoofed_client": "203.0.113.7"}),
        ("a private address", {"spoofed_client": "172.30.0.1"})],
    8: [("a 24 KiB header passed", {"header_status": 200}),
        ("the proxy's bare 413", {"body_reply": Reply(413, {}, b"")}),
        ("a 17 KiB body accepted", {"body_reply": Reply(201, {"content-type": "application/json"}, b"{}")})],
    9: [("tools/list refused with an agent UA", {"mcp_status": {"agent": 403, None: 200}}),
        ("tools/list refused without a UA", {"mcp_status": {"agent": 200, None: 401}})],
}  # fmt: skip


@pytest.mark.parametrize(
    ("check", "seed"),
    [pytest.param(check, seed, id=f"{check}: {name}") for check, seeds in SEEDS.items() for name, seed in seeds],
)
def test_each_check_seeded_to_fail_makes_the_script_fail(check: int, seed: dict[str, Any]) -> None:
    ok, results = _run(_Net(**seed))
    assert not ok
    also = [7] if seed.get("healthz", {}).get("status") == 503 else []  # a closed gate answers check 7's read too
    assert [r["check"] for r in results if not r["pass"]] == [check, *also]  # that check's line, and only it
    assert len(results) == 9  # the others still ran and printed


def test_a_check_that_raises_fails_with_its_error_not_the_run() -> None:
    class Broken(_Net):
        def plain(self, port: int) -> str:
            raise ConnectionResetError("reset by peer")

    ok, results = _run(Broken())
    assert not ok and results[2] == {"check": 3, "name": "port-80", "pass": False,
                                     "detail": "ConnectionResetError: reset by peer"}  # fmt: skip


def test_check_9_passes_on_the_app_s_401_problem_while_probe_api_key_is_absent() -> None:
    net = _Net(mcp_status={"agent": 401, None: 401})
    ok, _ = _run(net, (9,), api_key=None)
    assert ok
    assert all("Authorization" not in headers for _, path, headers in net.requests if path == "/v1/mcp")
    ok, results = _run(_Net(), (9,), api_key=None)  # a 200 without the key is not the fallback's answer
    assert not ok and "not the 401 problem" in results[0]["detail"]
    net = _Net()
    assert _run(net, (9,))[0]
    sent = [headers for _, path, headers in net.requests if path == "/v1/mcp"]
    assert [h.get("User-Agent") for h in sent] == [probe_module.AGENT, None]
    assert all(h["Authorization"] == f"Bearer {API_KEY.decode()}" for h in sent)


def test_check_2_expects_the_staging_chain_while_es_acme_dir_names_it_and_verifies_production() -> None:
    staging = _Net()
    assert _run(staging, (2,), staging=True)[0] and staging.verified == [False]
    production = _Net(cert=_cert(PRODUCTION))
    assert _run(production, (2,), staging=False)[0] and production.verified == [True]  # the system's trust store
    assert not _run(_Net(), (2,), staging=False)[0]  # the staging chain on the production CA fails
    assert not _run(replace(production), (2,), staging=True)[0]


def test_check_2_verifies_the_handshake_only_on_production() -> None:
    """Production's root is proved by the verified handshake (the system's trust store; ADR-085); the staging roots are
    in no trust store, so staging reads the chain by name only."""
    for staging, verify in ((True, False), (False, True)):
        net = _Net(cert=_cert(CURRENT_STAGING if staging else PRODUCTION))
        assert _run(net, (2,), staging=staging)[0]
        assert net.verified == [verify]


# (case, issuer, the CA issuer_ca answers). Check 2 passes exactly when that CA is the expected one.
ISSUERS: list[tuple[str, tuple[tuple[str, str], ...], str | None]] = [
    ("the current staging chain (marker in CN)", CURRENT_STAGING, "staging"),
    ("the older staging chain (marker in O and CN)", OLDER_STAGING, "staging"),
    ("the older staging O, an unmarked CN", (("organizationName", "(STAGING) Let's Encrypt"), ("commonName", "E1")),
     "staging"),
    ("the marker in lower case", (("organizationName", "Let's Encrypt"), ("commonName", "(staging) Fake Fig E9")),
     "staging"),
    ("a production chain", PRODUCTION, "production"),
    ("the marker in O only", (("organizationName", "(STAGING) Let's Encrypt"), ("commonName", "YE1")), "staging"),
    ("the marker in OU only", (("organizationName", "Let's Encrypt"), ("organizationalUnitName", "(STAGING) Unit"),
                               ("commonName", "YE1")), "staging"),
    ("Caddy's local CA", (("organizationName", "Caddy Local Authority"),
                          ("commonName", "Caddy Local Authority - ECC Intermediate")), None),
    ("another CA", (("countryName", "US"), ("organizationName", "Google Trust Services"), ("commonName", "WE1")), None),
    ("a staging root's ISRG", (("organizationName", "ISRG"), ("commonName", "(STAGING) Yearning Yucca Root YE")), None),
    ("no organisation", (("commonName", "(STAGING) Artificial Amaranth YE1"),), None),
    ("no organisation, unmarked", (("commonName", "YE1"),), None),
    ("a multi-valued RDN", (("organizationName", "Let's Encrypt + organizationalUnitName    = (STAGING) Unit"),
                            ("commonName", "YE1")), None),
]  # fmt: skip


@pytest.mark.parametrize(("issuer", "ca"), [pytest.param(i, ca, id=name) for name, i, ca in ISSUERS])
@pytest.mark.parametrize("staging", [True, False], ids=["staging expected", "production expected"])
def test_check_2_passes_only_the_expected_ca_s_issuer_and_names_it(
    issuer: tuple[tuple[str, str], ...], ca: str | None, *, staging: bool
) -> None:
    cert = _cert(issuer)
    assert issuer_ca(cert) == ca
    expected = "staging" if staging else "production"
    ok, results = _run(_Net(cert=cert), (2,), staging=staging)
    assert ok is (ca == expected)
    detail = results[0]["detail"]
    names = f"issuer O={json.dumps(cert.organization)}, CN={json.dumps(cert.common_name)}"
    assert names in detail  # on a pass as on a fail: the live read records which certificate it met
    assert detail == (
        f"ok: {names} ({ca})" if ok else f"{names} is {probe_module.CA_NAMES[ca]}, not the {expected} CA's"
    )


def test_check_2_s_pass_line_names_the_issuer_and_the_ca_and_the_others_read_ok() -> None:
    ok, results = _run(_Net())
    assert ok
    names = 'issuer O="Let\'s Encrypt", CN="(STAGING) Artificial Amaranth YE1"'
    assert results[1] == {"check": 2, "name": "tls", "pass": True, "detail": f"ok: {names} (staging)"}
    assert [r["detail"] for r in results if r["check"] != 2] == ["ok"] * 8


def test_check_2_s_fail_line_is_the_one_h18_item_4_needed() -> None:
    """The production certificate while ``ES_ACME_DIR`` names staging, and the reverse: each detail names O and CN."""
    _, results = _run(_Net(cert=_cert(PRODUCTION)), (2,), staging=True)
    assert results[0]["detail"] == \
        'issuer O="Let\'s Encrypt", CN="YE1" is the production CA\'s, not the staging CA\'s'  # fmt: skip
    _, results = _run(_Net(), (2,), staging=False)
    staging = 'issuer O="Let\'s Encrypt", CN="(STAGING) Artificial Amaranth YE1"'
    assert results[0]["detail"] == f"{staging} is the staging CA's, not the production CA's"


def test_check_7_off_the_vm_accepts_no_global_address_but_never_the_spoofed_one() -> None:
    local = _Net(healthz={"status": "ok", "release": RELEASE, "client_ip": None})
    assert _run(local, (7,), local=True)[0]
    assert not _run(local, (7,))[0]  # on the VM the caller is a global address
    assert not _run(_Net(spoofed_client="203.0.113.7"), (7,), local=True)[0]


def test_every_request_goes_to_the_public_name() -> None:
    net = _Net()
    _run(net)
    hosts = {headers["Host"] for _, _, headers in net.requests}
    assert hosts == {HOST, "other-name.invalid"}  # the second only in check 4's wrong-Host request


# OpenSSL 3.5.10's output for a P-256 certificate made for this test (`openssl x509 -inform DER -noout -issuer -enddate
# -ext subjectAltName -nameopt multiline`), recorded once on debian:trixie-slim: Let's Encrypt's older staging names.
OPENSSL_OUTPUT = """issuer=
    countryName               = US
    organizationName          = (STAGING) Let's Encrypt
    commonName                = (STAGING) Ersatz Edamame E1
notAfter=Jan 22 14:44:55 2027 GMT
X509v3 Subject Alternative Name: \n    DNS:search.example.test
"""
# OpenSSL 3.5.9's output (Debian 13.8, the es-app image, --network none), the same command, recorded once on
# 2026-12-26 for M4c.9d: a leaf (SAN DNS:search.example.test) from a throwaway P-256 CA named as each issuer.
CURRENT_STAGING_OUTPUT = """issuer=
    countryName               = US
    organizationName          = Let's Encrypt
    commonName                = (STAGING) Artificial Amaranth YE1
notAfter=Jan 25 17:37:02 2027 GMT
X509v3 Subject Alternative Name: \n    DNS:search.example.test
"""
PRODUCTION_OUTPUT = """issuer=
    countryName               = US
    organizationName          = Let's Encrypt
    commonName                = YE1
notAfter=Jan 25 17:37:02 2027 GMT
X509v3 Subject Alternative Name: \n    DNS:search.example.test
"""
# A CA named /C=US/O=Let's Encrypt+OU=(STAGING) Unit/CN=YE1 (openssl req -multivalue-rdn): one line for the RDN.
MULTI_VALUED_OUTPUT = """issuer=
    countryName               = US
    organizationName          = Let's Encrypt + organizationalUnitName    = (STAGING) Unit
    commonName                = YE1
notAfter=Jan 25 17:37:02 2027 GMT
X509v3 Subject Alternative Name: \n    DNS:search.example.test
"""
# A leaf of the production CA with the subject /O=Not The Issuer/CN=search.example.test, printed with `-subject -issuer`
# and `-issuer -subject`: the subject's indented block comes before, then after, the issuer's.
SUBJECT_FIRST_OUTPUT = """subject=
    organizationName          = Not The Issuer
    commonName                = search.example.test
issuer=
    countryName               = US
    organizationName          = Let's Encrypt
    commonName                = YE1
notAfter=Jan 25 17:37:13 2027 GMT
X509v3 Subject Alternative Name: \n    DNS:search.example.test
"""
ISSUER_FIRST_OUTPUT = """issuer=
    countryName               = US
    organizationName          = Let's Encrypt
    commonName                = YE1
subject=
    organizationName          = Not The Issuer
    commonName                = search.example.test
notAfter=Jan 25 17:37:13 2027 GMT
X509v3 Subject Alternative Name: \n    DNS:search.example.test
"""
END = datetime(2027, 1, 25, 17, 37, 2, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "issuer", "end"),
    [
        pytest.param(OPENSSL_OUTPUT, OLDER_STAGING, datetime(2027, 1, 22, 14, 44, 55, tzinfo=UTC), id="older staging"),
        pytest.param(CURRENT_STAGING_OUTPUT, CURRENT_STAGING, END, id="current staging"),
        pytest.param(PRODUCTION_OUTPUT, PRODUCTION, END, id="production"),
        pytest.param(MULTI_VALUED_OUTPUT, (("countryName", "US"), ("organizationName", "Let's Encrypt + "
                     "organizationalUnitName    = (STAGING) Unit"), ("commonName", "YE1")), END, id="multi-valued RDN"),
        pytest.param(SUBJECT_FIRST_OUTPUT, PRODUCTION, END.replace(second=13), id="the subject's block first"),
        pytest.param(ISSUER_FIRST_OUTPUT, PRODUCTION, END.replace(second=13), id="the subject's block after"),
    ],
)  # fmt: skip
def test_parse_x509_reads_every_issuer_attribute_in_order_the_sans_and_the_end(
    text: str, issuer: tuple[tuple[str, str], ...], end: datetime
) -> None:
    assert parse_x509(text) == CertInfo(issuer, (HOST,), end)


def test_parse_x509_reads_the_ca_of_each_recorded_issuer() -> None:
    assert [issuer_ca(parse_x509(t)) for t in (OPENSSL_OUTPUT, CURRENT_STAGING_OUTPUT, PRODUCTION_OUTPUT)] == [
        "staging", "staging", "production"]  # fmt: skip
    cert = parse_x509(OPENSSL_OUTPUT)
    assert (cert.organization, cert.common_name) == ("(STAGING) Let's Encrypt", "(STAGING) Ersatz Edamame E1")
    assert parse_x509(OPENSSL_OUTPUT.replace(f"DNS:{HOST}", f"DNS:{HOST}, DNS:other.test")).san == (HOST, "other.test")
    assert (_cert(()).organization, _cert(()).common_name) == ("", "")  # absent reads as empty


def test_parse_x509_refuses_an_output_without_an_issuer_or_an_end() -> None:
    issuer_block = PRODUCTION_OUTPUT.split("notAfter=", 1)[0]
    with pytest.raises(ValueError, match="no issuer"):
        parse_x509(PRODUCTION_OUTPUT.removeprefix(issuer_block))  # no issuer= line
    with pytest.raises(ValueError, match="issuer with no attribute"):
        parse_x509(PRODUCTION_OUTPUT.replace(issuer_block, "issuer=\n"))  # an empty block
    with pytest.raises(ValueError, match="no issuer"):
        parse_x509(SUBJECT_FIRST_OUTPUT.replace(issuer_block, ""))  # only the subject's block
    with pytest.raises(ValueError, match="issuer with no attribute"):  # the one-line form
        parse_x509(PRODUCTION_OUTPUT.replace(issuer_block, "issuer=C = US, O = Let's Encrypt, CN = YE1\n"))
    with pytest.raises(ValueError, match="notAfter"):
        parse_x509(PRODUCTION_OUTPUT.replace("notAfter=Jan 25 17:37:02 2027 GMT\n", ""))

    class Unnamed(_Net):  # SystemNet.x509 hands openssl's output to parse_x509
        def x509(self, der: bytes) -> CertInfo:
            return parse_x509(PRODUCTION_OUTPUT.replace(issuer_block, "issuer=\n"))

    ok, results = _run(Unnamed(), (2,))
    assert not ok and results[0]["detail"] == "ValueError: openssl printed an issuer with no attribute"


PRODUCTION_DIR = "https://acme-v02.api.letsencrypt.org/directory"


@pytest.mark.parametrize(
    ("content", "staging"),
    [
        pytest.param(None, True, id="no file"),
        pytest.param("ES_CCNEWS_CONTACT_URL=https://example.test/contact\n", True, id="no ES_ACME_DIR line"),
        pytest.param("ES_ACME_DIR=\n", True, id="an empty value"),
        pytest.param(f"ES_ACME_DIR={probe_module.STAGING}\n", True, id="the staging directory"),
        pytest.param(f"ES_ACME_DIR={PRODUCTION_DIR}\n", False, id="the production directory"),
        # Compose's --env-file reading (Docker's ".env file syntax"; a duplicate's last line, read on Compose 2.40.3):
        pytest.param(f"ES_ACME_DIR={probe_module.STAGING}\nES_ACME_DIR={PRODUCTION_DIR}\n", False, id="last line wins"),
        pytest.param(f"ES_ACME_DIR={PRODUCTION_DIR}\nES_ACME_DIR=\n", True, id="a last empty line wins"),
        pytest.param(f"ES_ACME_DIR='{PRODUCTION_DIR}'\n", False, id="single quotes"),
        pytest.param(f'ES_ACME_DIR="{PRODUCTION_DIR}"\n', False, id="double quotes"),
        pytest.param("ES_ACME_DIR=''\n", True, id="empty single quotes"),
        pytest.param(f"ES_ACME_DIR={PRODUCTION_DIR} # since the probe passed\n", False, id="an unquoted comment"),
        pytest.param(f'ES_ACME_DIR="{probe_module.STAGING}" # back on staging\n', True, id="a quoted comment"),
        pytest.param(f"# ES_ACME_DIR={PRODUCTION_DIR}\n", True, id="a commented-out line"),
        pytest.param(f"export ES_ACME_DIR={PRODUCTION_DIR}\n", False, id="export"),
        pytest.param(f"  ES_ACME_DIR : {PRODUCTION_DIR}  \n", False, id="a colon and spaces"),
        pytest.param(f"\ufeffES_ACME_DIR={PRODUCTION_DIR}\n", False, id="a byte-order mark"),
    ],
)
def test_the_expectation_follows_es_acme_dir_as_compose_reads_the_host_env(
    tmp_path: Path, content: str | None, *, staging: bool
) -> None:
    path = tmp_path / "host.env"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert acme_staging(path) is staging


def test_the_host_env_values_are_compose_s(tmp_path: Path) -> None:
    """Docker's page: an unquoted ``#`` without a space before it is kept; single quotes are literal but for ``\\'``;
    double quotes take ``\\n``, ``\\t``, ``\\\\`` and ``\\"``."""
    path = tmp_path / "host.env"
    path.write_text(
        "A=VAL# not a comment\nB='Let\\'s go!'\nC='some\\tvalue'\nD=\"some\\tvalue\"\nE=\"{\\\"k\\\": 1}\"\n"
        "F=\"VAL # not a comment\"\nG=some\\tvalue\nI=VAL\t# a tab is no comment's space\n\n# H=x\n", encoding="utf-8"
    )  # fmt: skip
    assert read_env_file(path) == {"A": "VAL# not a comment", "B": "Let's go!", "C": "some\\tvalue", "D": "some\tvalue",
                                   "E": '{"k": 1}', "F": "VAL # not a comment", "G": "some\\tvalue",
                                   "I": "VAL\t# a tab is no comment's space"}  # fmt: skip


def test_the_expectation_s_default_is_compose_prod_s() -> None:
    text = (Path(__file__).resolve().parents[2] / "compose.prod.yaml").read_text(encoding="utf-8")
    assert f"ES_ACME_DIR: ${{ES_ACME_DIR:-{probe_module.STAGING}}}" in text


def test_system_net_reads_port_80_refused_or_open() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        assert SystemNet(HOST, "127.0.0.1").plain(port) == "open:0 bytes"
    assert SystemNet(HOST, "127.0.0.1").plain(port) == "refused"  # closed now: a reset, nothing sent
