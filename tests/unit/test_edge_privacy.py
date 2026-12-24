"""The rendered privacy text against Part 09 §9.14, item by item, and the 30-day life of a block entry (M4c.6 AC-8;
REQ-F1-24). §9.14 is read from the ratified spec source, so a text that drifts from it fails here; the approved text
(M4b.4, HUMAN-H14) is never edited by this ticket: a gap this check finds goes to the operator. The settings behind
the text's periods are read from where they live (the log bucket, ``es-edge``, the host ops check), so a text that
promises 30 days and a system that keeps 31 cannot both pass."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from es_host.edge import MAX_BLOCK
from es_infra.observability import LOG_RETENTION_DAYS

from es.console.legal import INVENTED_VALUES
from es.shell.accounts import SIGNUP_COOKIE
from es.shell.oauth import OAUTH_COOKIE
from es.shell.sessions import SESSION_COOKIE
from tests.support.pins import REPO_ROOT
from tests.unit.test_host_ops_check import NOW, Host, edge
from tests.unit.test_legal_texts import _flat, _page, _section

SPEC = REPO_ROOT / "docs/spec_src/09_edge-deployment-ops.md"
# §9.14's processor names as the privacy text spells them (the text names the company and its owner in full)
AS_WRITTEN = {
    "Google Cloud": "Google Cloud Platform", "Anthropic": "Anthropic", "Voyage (MongoDB)": "Voyage AI (MongoDB)",
    "GitHub": "GitHub", "the mail provider": INVENTED_VALUES["MAIL_PROVIDER"],
}  # fmt: skip


def _items() -> dict[str, str]:
    """§9.14's bullets by their bold lead, line breaks folded."""
    match = re.search(r"^## 9\.14 .*?\n(.*?)(?=^## )", SPEC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert match is not None
    items = re.findall(r"^- \*\*(.+?)\*\*(.*?)(?=^- |\Z)", match.group(1), re.MULTILINE | re.DOTALL)
    return {lead.rstrip("."): " ".join(body.split()) for lead, body in items}


def _processors() -> list[str]:
    rows = _section(_page("/legal/privacy"), "Processors").splitlines()
    return [r.split("|")[1].strip() for r in rows if r.startswith("| ") and not r.startswith("| Processor")]


def test_section_9_14_has_the_four_items_this_check_covers() -> None:
    assert set(_items()) == {"Processors", "Let's Encrypt", "Addresses", "Naming rule"}


def test_the_processors_are_section_9_14s_and_lets_encrypt_and_no_other() -> None:
    """No network stands in front of the VM: the processors table is closed, and §9.14's list is its every row."""
    listed = _items()["Processors"]
    names = re.match(r"that see traffic or content: (.*?)\. No network", listed)
    assert names is not None, listed
    folded = re.sub(r" \((sign-in|Part 02 §2\.10)\)", "", names.group(1)).replace(" and, for intake mail only,", ",")
    spec_names = [n.strip() for n in folded.split(",")]
    assert sorted(spec_names) == sorted(AS_WRITTEN), spec_names
    assert "No network stands in front of the VM" in listed
    assert sorted(_processors()) == sorted([*AS_WRITTEN.values(), "Let's Encrypt"])
    assert "No other vendor receives document text or query text" in _flat(_page("/legal/privacy"))


def test_only_host_prefixed_cookies_exist_and_the_text_lists_every_one() -> None:
    assert "Only `__Host-` cookies exist" in _items()["Processors"]
    cookies = _section(_page("/legal/privacy"), "Cookies")
    named = re.findall(r"`([^`\s]+)`", cookies)
    assert named and all(n.startswith("__Host-") for n in named)
    assert set(named) == {SESSION_COOKIE, OAUTH_COOKIE, SIGNUP_COOKIE} and "There are no others." in cookies


def test_lets_encrypt_receives_the_host_name_only_and_the_certificate_is_public() -> None:
    assert _items()["Let's Encrypt"] == ("receives the host name only; the certificate is public in "
                                         "certificate-transparency logs.")  # fmt: skip
    text = _flat(_page("/legal/privacy"))
    row = next(r for r in _section(_page("/legal/privacy"), "Processors").splitlines() if "Let's Encrypt" in r)
    assert "the hostname only; the certificate is public" in row
    assert "Let's Encrypt receives only the hostname. The certificate is public." in text


def test_addresses_are_kept_30_days_and_the_systems_keep_them_no_longer() -> None:
    item = _items()["Addresses"]
    for place in ("in the request log (30 days)", "in the proxy's error log (address and status, 30 days)",
                  "as block entries in `es-edge` and `es-deny-incident` (at most 30 days)"):  # fmt: skip
        assert place in item, place
    text = _flat(_page("/legal/privacy"))
    assert "Request logs, with the client IP address and, for search and Ask, the query text, are kept 30 days" in text
    assert "The proxy's error log holds the address and the status, no URI, for 30 days" in text
    assert "Addresses blocked for abuse are kept at most 30 days" in text
    assert LOG_RETENTION_DAYS == 30  # the log bucket both logs reach (§9.11)
    assert timedelta(days=30) == MAX_BLOCK  # es-edge caps a block at 30 days


def test_the_naming_rule_holds_in_the_privacy_text() -> None:
    """No third-party edge network service is a component: the text describes none in front of the service."""
    assert "No third-party edge network service is a component" in _items()["Naming rule"]
    text = _page("/legal/privacy")
    assert not re.search(r"\bCDN\b|content delivery|edge network|DDoS|web application firewall", text, re.IGNORECASE)


@pytest.mark.parametrize(("age", "alerts"), [(timedelta(days=29), False), (timedelta(days=30), False),
                                             (timedelta(days=30, seconds=1), True)])  # fmt: skip
def test_a_host_block_entry_older_than_30_days_raises_block_old(tmp_path: object, age: timedelta, alerts: bool) -> None:
    """REQ-F1-24's job: the host ops check's ``block-old`` row (M4c.3b) alerts on a block entry older than 30 days.
    The ``es-deny-incident`` rule's half is D-M4c.3b-1 (OPEN): ``es-vm@`` cannot read the firewall."""
    host = Host(tmp_path)  # type: ignore[arg-type]
    until = (NOW + timedelta(days=1)).isoformat()
    block = {"cidr": "198.51.100.0/24", "since": (NOW - age).isoformat(), "until": until}
    host.fake.status = edge(NOW, blocks=[block])
    assert ("block-old" in host.run()) is alerts
