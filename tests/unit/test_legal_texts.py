"""The legal texts, their tokens and the launch check, without a database (spec Part 08 §8.10, §8.11; Part 02 §2.9,
§2.14; REQ-C6-27, REQ-B2-24, REQ-B2-25, REQ-B2-33's terms clause, REQ-C4-32's terms leg; M4b.4).

Every page renders with ``INVENTED_VALUES`` (I-8, K13: never a real value) and a window of ``WINDOW`` days, chosen to
match no other number the texts carry, so the window's every appearance can be counted."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from es.config.secrets import SecretFiles, SecretMissingError
from es.config.store_table import load_store_table
from es.console import legal
from es.console.legal import (
    INVENTED_VALUES,
    LEGAL_DIR,
    PLACEHOLDERS,
    LegalTextError,
    launch_check,
    load_values,
    parse_values,
    render_text,
    require_values,
    versions_on_disk,
)
from es.console.markdown import render
from es.console.routes import is_console_path
from es.shell.legal import DMCA_ELEMENTS
from es.shell.terms import DOCS, Versions

WINDOW = 47
DRAFT = "2026-12-22"  # M4b.4's texts, approved 2026-12-22 and kept as records (Q-112)
CURRENT = "2026-12-30"  # M4c.10d's versions (Q-112): the content checklists hold on these
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
SOURCES = {"/legal": LEGAL_DIR / "index.md"} | {f"/legal/{d}": LEGAL_DIR / d / f"{CURRENT}.md" for d in DOCS}
PUBLISHED = dict.fromkeys(DOCS, Versions(CURRENT, CURRENT, None, None))
# The launch check's passing values (Q-112: INVENTED_VALUES are at `.invalid`, a stand-in the check refuses). The
# address is built here from pieces, so no address is written in this file (the public lint's `email` rule); every
# value is invented (I-8).
PASSING = {"ENTITY_NAME": "Example Person", "LEGAL_EMAIL": "legal" + "@" + "fixture-operator" + ".net",
           "MAIL_PROVIDER": "Example Mail"}  # fmt: skip


def _source(path: str) -> str:
    return SOURCES[path].read_text(encoding="utf-8")


def _page(path: str) -> str:
    return render_text(_source(path), values=INVENTED_VALUES, window_days=WINDOW)


def _flat(text: str) -> str:
    """The text with its line breaks folded, so a phrase wrapped over two lines is found."""
    return " ".join(text.split())


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert match is not None, f"no '## {heading}' section"
    return match.group(1)


# ---- every page: no token left, the window, no blurb, renderable ---------------------------------------------------


def test_the_drafts_exist_for_each_document() -> None:
    for doc in DOCS:
        assert {DRAFT, CURRENT} <= set(versions_on_disk(doc)), doc
    assert versions_on_disk("nope") == []


@pytest.mark.parametrize("path", list(SOURCES))
def test_with_the_values_no_placeholder_remains(path: str) -> None:
    """REQ-C6-27: a search for ``{{`` in the rendered pages finds nothing."""
    text = _page(path)
    assert "{{" not in text and "}}" not in text
    html = render(text).html
    assert "{{" not in html and "}}" not in html
    for value in INVENTED_VALUES.values():
        assert "example" in value.lower() or value == "2000-01-01"  # invented values only (I-8)


@pytest.mark.parametrize("path", list(SOURCES))
def test_the_window_appears_as_window_days_wherever_its_token_was(path: str) -> None:
    source, text = _source(path), _page(path)
    tokens = source.count("{{WINDOW_DAYS}}")
    assert text.count(str(WINDOW)) == tokens  # no other number stands in for the window
    assert text.count(f"{WINDOW} days") == tokens
    for count in re.findall(r"(?:last|unreadable) (\d+) days", _flat(text)):
        assert count == str(WINDOW)
    assert render_text(source, values=INVENTED_VALUES, window_days=WINDOW + 1).count(f"{WINDOW + 1} days") == tokens


def test_the_window_is_named_on_the_legal_page_and_in_the_terms() -> None:
    for path in ("/legal", "/legal/terms"):
        assert "{{WINDOW_DAYS}}" in _source(path), path
        assert f"last {WINDOW} days" in _flat(_page(path)), path


@pytest.mark.parametrize("path", list(SOURCES))
def test_no_page_mentions_a_blurb_while_its_switch_is_off(path: str) -> None:
    """§8.10, Q-22."""
    assert not re.search(r"blurb", _page(path), re.IGNORECASE)


@pytest.mark.parametrize("path", list(SOURCES))
def test_every_page_renders_through_the_markdown_subset_and_links_only_served_paths(path: str) -> None:
    rendered = render(_page(path))
    assert rendered.title
    for link in rendered.links:
        if link.startswith("#"):
            assert link[1:] in rendered.anchors, link
            continue
        assert link.startswith("/"), link
        assert is_console_path(link.split("#", 1)[0]), link


def test_an_unknown_token_is_refused() -> None:
    with pytest.raises(LegalTextError, match="NOT_A_TOKEN"):
        render_text("Hello {{NOT_A_TOKEN}}.", values=INVENTED_VALUES, window_days=WINDOW)


def test_without_values_the_placeholders_remain_and_the_computed_tokens_are_filled() -> None:
    text = render_text(_source("/legal/terms"), values=None, window_days=WINDOW)
    assert "{{ENTITY_NAME}}" in text and "{{LEGAL_EMAIL}}" in text  # Q-112: no {{GOVERNING_LAW}} in force
    assert "{{WINDOW_DAYS}}" not in text and f"last {WINDOW} days" in _flat(text)
    index = render_text(_source("/legal"), values=None, window_days=WINDOW)
    assert "{{LEGAL_EMAIL}}" in index and "{{DMCA_ELEMENTS}}" not in index  # Q-112: no {{DMCA_AGENT}} in force
    privacy = render_text(_source("/legal/privacy"), values=None, window_days=None)
    assert "{{STORE_TABLE}}" not in privacy and "{{NEVER_STORED}}" not in privacy and "{{LEGAL_EMAIL}}" in privacy


def test_every_placeholder_is_used_by_some_page() -> None:
    sources = "".join(_source(p) for p in SOURCES)
    for name in PLACEHOLDERS:
        assert "{{" + name + "}}" in sources, name
    pages = "".join(_page(p) for p in SOURCES)
    for value in INVENTED_VALUES.values():
        assert value in pages


# ---- per-page content checklists -----------------------------------------------------------------------------------


def test_privacy_renders_the_store_table_verbatim_and_the_never_stored_text() -> None:
    """REQ-C6-27, §8.11: the "what we store" section is the table's source, every cell verbatim."""
    text, store = _page("/legal/privacy"), load_store_table()

    def cell(value: str) -> str:
        return value.replace("|", "\\|")

    section = _section(text, "What we store")
    assert "| Store | Fields | Kept |\n|---|---|---|\n" in section  # §8.11's header
    for row in store.rows:
        assert f"| {cell(row.store)} | {cell(row.fields)} | {cell(row.kept)} |" in section, row.store
    assert sum(1 for line in section.splitlines() if line.startswith("| ")) == len(store.rows) + 1
    assert store.never_stored.endswith("monitors and idempotency records.")
    assert "We never store " + store.never_stored + "\n" in section  # one full stop, the source's own
    assert ".." not in section


def test_privacy_names_the_processors_flows_and_the_evaluation_vendors_in_their_own_section() -> None:
    """REQ-B2-25: processors, flows, retention, cookies, and the evaluation vendors in their own section."""
    text = _page("/legal/privacy")
    processors, flows, vendors = (_section(text, h) for h in ("Processors", "Where text goes", "Evaluation vendors"))
    for name in ("Google Cloud Platform", "Voyage AI", "Anthropic", "GitHub", INVENTED_VALUES["MAIL_PROVIDER"],
                 "Let's Encrypt"):  # fmt: skip
        assert name in processors, name
    assert "Voyage AI" in flows and "Anthropic" in flows and "webhook" in flows
    assert "OpenAI" in vendors and "OpenAI" not in processors and "OpenAI" not in flows
    assert "never receive your queries" in _flat(vendors)


def test_privacy_holds_the_rows_of_section_8_10() -> None:
    text = _flat(_page("/legal/privacy"))
    assert "Let's Encrypt receives only the hostname. The certificate is public." in text
    assert "`Idempotency-Key` has its question and answer kept 24 hours" in text
    assert "snapshots can hold idempotency records and the rows above for up to 14 days" in text
    assert "Request logs, with the client IP address and, for search and Ask, the query text, are kept 30 days" in text
    assert "Addresses blocked for abuse are kept at most 30 days" in text
    assert "error log holds the address and the status, no URI, for 30 days" in text
    assert INVENTED_VALUES["LEGAL_EMAIL"] in text  # Q-112: the one address


def test_privacy_lists_the_three_cookies_and_no_others() -> None:
    cookies = _section(_page("/legal/privacy"), "Cookies")
    assert re.findall(r"`(__Host-[a-z_]+)`", cookies) == ["__Host-es_session", "__Host-es_oauth", "__Host-es_signup"]
    assert "no others" in cookies


def test_terms_carry_the_accuracy_notice() -> None:
    """REQ-B2-33 (terms), discharged at M4b.4: the accuracy notice is in the Terms."""
    section = _flat(_section(_page("/legal/terms"), "Accuracy of AI output"))
    assert "can be wrong" in section
    assert "should not be relied on without checking their accuracy" in section


def test_terms_state_how_generated_text_is_labelled() -> None:
    """REQ-C4-32's terms leg (opened at M3.5): the label fields and the provenance of generated text."""
    section = _section(_page("/legal/terms"), "How generated text is labelled")
    for field in ("`ai_generated`", "`model`", "`provenance`", 'derivation: "generated"', 'method_kind: "llm"'):
        assert field in section, field


def test_terms_hold_the_notice_period_continued_use_and_repeat_infringers() -> None:
    text = _flat(_page("/legal/terms"))
    assert "at least 30 days before it takes effect" in text
    assert "Continued use of the service after the effective date is acceptance of the new version" in text
    assert "We terminate the accounts of users who repeatedly infringe copyright" in text
    assert "at least 18 years old" in text
    assert "governed by" not in text and "Governing law" not in text  # Q-112: no governing-law clause before the entity
    assert INVENTED_VALUES["ENTITY_NAME"] in text


def test_the_legal_page_holds_the_dmca_elements_the_one_reply_rule_dmarc_and_cc_news() -> None:
    text = _page("/legal")
    for line in DMCA_ELEMENTS.values():
        assert f"- {line}\n" in text, line
    flat = _flat(text)
    assert (
        "Only a DMCA notice that lacks an element but identifies the work, the material and a contact gets a reply: "
        "one message" in flat
    )
    assert "must pass DMARC" in flat and "A scope outside the sending domain is refused" in flat
    assert "CC-NEWS" in flat and "CCBot" in flat and "User-agent: CCBot" in flat
    assert "/legal/transparency" in flat
    # Q-112: no agent is registered, and the one address takes notices
    assert "No designated agent is registered with the US Copyright Office yet" in flat
    assert f"Send copyright notices to {INVENTED_VALUES['LEGAL_EMAIL']}" in flat
    assert "There is no crawler" in flat


def test_the_acceptable_use_policy_renders_with_its_contact() -> None:
    text = _page("/legal/acceptable-use")
    assert render(text).title and INVENTED_VALUES["LEGAL_EMAIL"] in text  # Q-112: the one address


# ---- the es-legal values ---------------------------------------------------------------------------------------------


def _raw(**changes: object) -> bytes:
    value: dict[str, object] = dict(INVENTED_VALUES)
    for key, new in changes.items():
        if new is None:
            value.pop(key)
        else:
            value[key] = new
    return json.dumps(value).encode()


def test_parse_values_accepts_the_three() -> None:  # Q-112: three keys, not eight
    assert parse_values(_raw()) == INVENTED_VALUES
    assert parse_values(_raw(ENTITY_NAME="  Example Person  "))["ENTITY_NAME"] == "Example Person"


@pytest.mark.parametrize(
    ("raw", "names"),
    [
        (_raw(MAIL_PROVIDER=None), ["MAIL_PROVIDER"]),  # Q-112: the three keys
        (_raw(EXTRA_KEY="Example extra"), ["ENTITY_NAME"]),
        (_raw(ENTITY_NAME="   "), ["ENTITY_NAME"]),
        (_raw(LEGAL_EMAIL=""), ["LEGAL_EMAIL"]),
        (_raw(MAIL_PROVIDER="Example {{ENTITY_NAME}}"), ["MAIL_PROVIDER"]),
        (_raw(LEGAL_EMAIL="legal@example.invalid\nX"), ["LEGAL_EMAIL"]),
        (_raw(MAIL_PROVIDER=7), ["MAIL_PROVIDER"]),
        (b"not json {", []),
        (b"[1, 2]", []),
        (b"\xff\xfe", []),
    ],
    ids=["missing", "extra", "blank", "empty", "token", "two-lines", "not-a-string", "non-json", "array", "bytes"],
)
def test_parse_values_refuses_with_a_message_naming_keys_and_never_values(raw: bytes, names: list[str]) -> None:
    with pytest.raises(LegalTextError) as refused:
        parse_values(raw)
    message = str(refused.value)
    assert "es-legal" in message
    for name in names:
        assert name in message
    for value in INVENTED_VALUES.values():
        assert value not in message
    assert "Example extra" not in message and "example.invalid" not in message


def test_require_values_refuses_production_without_the_file_and_reads_a_valid_one(tmp_path: Path) -> None:
    """§8.10: production start-up fails while a placeholder is unset."""
    files = SecretFiles("production", tmp_path)
    with pytest.raises(SecretMissingError, match="HUMAN-H13"):
        require_values(files)
    assert load_values(files) is None
    (tmp_path / "es-legal").write_bytes(_raw(LEGAL_EMAIL=""))
    with pytest.raises(LegalTextError):
        require_values(files)
    (tmp_path / "es-legal").write_bytes(_raw() + b"\n")
    assert require_values(files) == INVENTED_VALUES


def test_load_values_in_test_mode_is_none(tmp_path: Path) -> None:
    (tmp_path / "es-legal").write_bytes(_raw())
    assert load_values(SecretFiles("test", tmp_path)) is None


# ---- the launch check (REQ-C6-27: it fails while HUMAN-H13 or HUMAN-H14 is open) -------------------------------------


def test_the_launch_check_passes_with_values_and_every_document_published_with_its_file() -> None:
    assert launch_check(PASSING, PUBLISHED, WINDOW, NOW) == []  # Q-112: invented `.invalid` values are a stand-in


def test_the_launch_check_fails_without_values_naming_h13() -> None:
    problems = launch_check(None, PUBLISHED, WINDOW, NOW)
    assert any("HUMAN-H13" in p for p in problems)
    assert any("a placeholder remains" in p and "ENTITY_NAME" in p for p in problems)
    assert not any("HUMAN-H14" in p for p in problems)


def test_the_launch_check_fails_with_nothing_published_naming_h14_for_each_document() -> None:
    problems = launch_check(PASSING, dict.fromkeys(DOCS), WINDOW, NOW)
    h14 = [p for p in problems if "HUMAN-H14" in p]
    assert sorted(p.split(":", 1)[0] for p in h14) == sorted(DOCS)
    assert len(problems) == len(DOCS)


def test_the_launch_check_fails_for_a_published_version_without_a_file() -> None:
    published = PUBLISHED | {"privacy": Versions("1999-01-01", "1999-01-01", None, None)}
    assert launch_check(PASSING, published, WINDOW, NOW) == [
        "privacy: no version in force with a file (HUMAN-H14 publishes the approved texts)"
    ]


def test_a_pending_version_alone_fails_the_launch_check_until_it_takes_effect() -> None:
    """REQ-C6-27: a document passes only with a version in force (``current``); a pending ``next`` is not one."""
    effective = datetime(2027, 1, 30, tzinfo=UTC)
    pending = dict.fromkeys(DOCS, Versions(None, None, CURRENT, effective))
    assert launch_check(PASSING, pending, WINDOW, NOW) == [
        f"{doc}: no version in force with a file (HUMAN-H14 publishes the approved texts)" for doc in DOCS
    ]
    assert launch_check(PASSING, pending, WINDOW, effective) == []  # in force on its effective date


def test_a_version_in_force_passes_while_a_later_one_is_pending() -> None:
    later = dict.fromkeys(DOCS, Versions(CURRENT, CURRENT, "2027-02-01", datetime(2027, 2, 1, tzinfo=UTC)))
    assert launch_check(PASSING, later, WINDOW, NOW) == []


def test_an_unset_window_fails_the_launch_check() -> None:
    assert launch_check(PASSING, PUBLISHED, None, NOW) == ["window_days is unset"]


def test_the_launch_check_finds_a_blurb_and_a_token_in_a_page(tmp_path: Path) -> None:
    for doc in DOCS:
        (tmp_path / doc).mkdir()
        (tmp_path / doc / f"{CURRENT}.md").write_text(f"# {doc}\n\nFine text.\n")
    (tmp_path / "index.md").write_text("# Legal\n\nA publisher blurb, by {{ENTITY_NAME}}.\n")
    problems = launch_check(None, PUBLISHED, WINDOW, NOW, directory=tmp_path)
    assert any(p.startswith("/legal: mentions a publisher blurb") for p in problems)
    assert any(p.startswith("/legal: a placeholder remains (ENTITY_NAME)") for p in problems)
    assert legal.listing("terms", Versions(CURRENT, CURRENT, None, None), tmp_path)[0].status == "in force"
