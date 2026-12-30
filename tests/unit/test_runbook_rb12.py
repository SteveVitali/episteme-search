"""RB-12, the takedown runbook, against the spec (spec Part 02 §2.9; Part 09 §9.13's RB-12 row; REQ-B2-21's
documentation test; M4b.4): the one reply's template byte for byte, the runbook's Trigger, Steps and Verify, the six
elements, and the 60 s target of a decided suppression."""

from __future__ import annotations

import re
from pathlib import Path

from es.shell.legal import DMCA_ELEMENTS, REPLY_TEMPLATE

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs" / "spec_src" / "02_content-policy.md"
RB12 = ROOT / "ops" / "runbook" / "RB-12.md"
_TEXT_BLOCK = re.compile(r"^```text\n(.*?)\n```$", re.MULTILINE | re.DOTALL)


def _text_blocks(path: Path) -> list[str]:
    return _TEXT_BLOCK.findall(path.read_text(encoding="utf-8"))


def _spec_template() -> str:
    """§2.9's template with its last line replaced by §2.9's pre-entity block (Q-112): the reply while no designated
    agent is registered. Both are read from the spec, never copied here."""
    blocks = _text_blocks(SPEC)
    [template] = [b for b in blocks if b.startswith("Subject: Your notice")]
    [line] = [b for b in blocks[blocks.index(template) + 1 :][:1] if "\n" not in b]
    head, agent = template.rsplit("\n", 1)
    assert "designated agent" in agent and "operator" in line, (agent, line)
    return f"{head}\n{line}"


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {heading}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert match is not None, f"RB-12 has no '## {heading}' section"
    return match.group(1)


def test_rb12_holds_section_2_9s_reply_template_byte_for_byte() -> None:
    template = _spec_template()
    assert template in _text_blocks(RB12)
    assert template.encode("utf-8") in RB12.read_bytes()


def test_the_command_prints_the_same_template() -> None:
    assert _spec_template() == REPLY_TEMPLATE


def test_rb12_has_trigger_steps_and_verify() -> None:
    text = RB12.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", text, re.MULTILINE)
    assert headings[:3] == ["Trigger", "Steps", "Verify"]
    steps = _section(text, "Steps")
    for command in ("legal add", "legal replied", "legal state", "suppression apply", "outlet flag", "--request"):
        assert command in steps, command
    assert "2 business days" in steps


def test_rb12_lists_the_six_elements_in_the_words_of_the_list() -> None:
    text = " ".join(RB12.read_text(encoding="utf-8").split())
    for line in DMCA_ELEMENTS.values():
        assert line in text, line


def test_rb12_verify_names_the_60_second_target() -> None:
    """REQ-B2-21: a decided suppression applies on every path within 60 s; the runbook's check names that target."""
    verify = " ".join(_section(RB12.read_text(encoding="utf-8"), "Verify").split())
    assert "Within 60 s" in verify or "within 60 s" in verify
    for path in ("404", "search", "summary"):
        assert path in verify, path


def test_the_pre_entity_line_holds_while_no_designation_is_configured_and_rb12_says_the_agents_line_returns() -> None:
    """§2.9 as amended (Q-112): the pre-entity line is the reply's last line while `[renewals] dmca_registered` is
    empty; RB-12 says the agent's line returns with the registration."""
    from es.config.ops import load_ops

    pre_entity = REPLY_TEMPLATE.endswith("<the operator's name>, operator of Episteme search")
    assert pre_entity == (load_ops().dmca_registered is None)
    flat = " ".join(RB12.read_text(encoding="utf-8").split())
    assert "returns with the registration" in flat and "dmca_registered" in flat
