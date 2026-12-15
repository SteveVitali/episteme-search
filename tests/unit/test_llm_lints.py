"""The rows ``prompt-rights``, ``prompt-builder``, ``system-prompt`` and, of M3.8 (AC9; I-3), ``evaluation-entry``
(``tests/lint/llm.py``; M3.3 AC1 to AC4;
REQ-C4-01, REQ-A3-10, REQ-A2-04, REQ-B2-10, REQ-C4-06): the shipped tree is clean, and each planted violation is
found."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.lint import harness
from tests.lint.llm import check_evaluation_entry, check_prompt_builder, check_prompt_rights, check_system_prompt
from tests.support.pins import REPO_ROOT

ROWS = {
    "import-anthropic": harness.check_anthropic,
    "prompt-rights": check_prompt_rights,
    "evaluation-entry": check_evaluation_entry,
    "prompt-builder": check_prompt_builder,
    "system-prompt": check_system_prompt,
}
PROMPT = "es/llm/prompts/system_v2.txt"


def _found(rule: str, root: Path, rel: str, body: str) -> set[tuple[str, str]]:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return {(v.path, v.rule) for v in ROWS[rule](root)}


def test_the_rows_are_rules_of_the_harness_and_the_tree_is_clean() -> None:
    assert set(ROWS) <= {r.id for r in harness.RULES}
    for check in ROWS.values():
        assert check(REPO_ROOT) == []


PLANTED = [
    # REQ-C4-01: a second importer of the SDK, and a call to it past call_claude.
    ("import-anthropic", "es/search/x.py", "import anthropic\n"),
    ("import-anthropic", "eval/es_eval/x.py", "from anthropic import AsyncAnthropic\n"),
    ("prompt-rights", "es/llm/x.py", "await sdk.messages.create(**params)\n"),
    ("prompt-rights", "es/llm/x.py", "await sdk.beta.messages.count_tokens(**params)\n"),
    ("prompt-rights", "es/llm/x.py", "from anthropic import AsyncAnthropic\n"),  # inside es/llm, but not its client
    ("prompt-rights", "es/llm/x.py", "await claude_sdk(settings).post('/v1/messages', body=params)\n"),
    # REQ-A3-10, REQ-A2-04: a call path without prompt_rights, or with it out of sight.
    ("prompt-rights", "es/api/x.py", "await claude.call_claude(route='ask', request=r, budget_ctx=c)\n"),
    ("prompt-rights", "es/mcp/x.py", "await claude.call_claude(route='ask', prompt_rights=None, request=r)\n"),
    ("prompt-rights", "es/api/x.py", "await claude.call_claude(route='ask', prompt_rights=[], request=r)\n"),
    ("prompt-rights", "es/api/x.py", "await claude.call_claude(**arguments)\n"),
    ("prompt-rights", "es/api/x.py", "await claude.call_claude('ask', rights, request, prompt_rights=rights)\n"),
    ("prompt-rights", "eval/es_eval/x.py", "ask = partial(claude.call_claude, route='ask')\n"),
    ("prompt-rights", "es/llm/evaluation.py", "await sdk.messages.create(**params)\n"),  # its Batches, and no more
    ("prompt-rights", "es/llm/evaluation.py", "from anthropic import AsyncAnthropic\n"),
    ("prompt-rights", "eval/es_eval/x.py", "await sdk.messages.batches.create(requests=r)\n"),
    # M3.8: the evaluation entry in a product module, by each form of import.
    ("evaluation-entry", "es/api/x.py", "from es.llm.evaluation import EvaluationClaude\n"),
    ("evaluation-entry", "es/worker/x.py", "import es.llm.evaluation\n"),
    ("evaluation-entry", "es/llm/x.py", "from es.llm import evaluation\n"),
    ("evaluation-entry", "es/llm/x.py", "from .evaluation import evaluation_claude\n"),
    ("evaluation-entry", "es/llm/x.py", "from . import evaluation\n"),
    # REQ-B2-10: another reader of text for a prompt, another maker of requests, the client beside article text.
    ("prompt-builder", "es/llm/x.py", 'SQL = "SELECT body FROM llm_eligible_documents WHERE document_id = %s"\n'),
    ("prompt-builder", "es/api/x.py", 'SQL = "SELECT body FROM llm_eligible_documents"\n'),
    ("prompt-builder", "es/llm/x.py", "request = ClaudeRequest('ask', model, effort, 1, prompt, text, ())\n"),
    ("prompt-builder", "es/api/x.py", "request = builder.FittedRequest(request, 1)\n"),
    ("prompt-builder", "es/ingest/x.py",
     'from es.llm.client import Claude\nSQL = "SELECT body FROM document_texts WHERE document_id = %s"\n'),
    ("prompt-builder", "es/llm/builder.py", "import anthropic\n"),
    # REQ-C4-06: volatile content in the prompt text or in the request's system value.
    ("system-prompt", PROMPT, "Today is 2026-12-15.\n"),
    ("system-prompt", PROMPT, "Answer for {account}.\n"),
    ("system-prompt", PROMPT, "Answer for $account.\n"),
    ("system-prompt", PROMPT, "The request is req_01ab.\n"),
    ("system-prompt", "es/llm/x.py", 'body = {"system": [{"type": "text", "text": f"{prompt} {today}"}]}\n'),
    ("system-prompt", "es/llm/x.py", 'body["system"] = prompt + str(request_id)\n'),
    ("system-prompt", "es/llm/x.py", "sdk.messages.create(system=prompt.replace('X', day))\n"),
    ("system-prompt", "es/llm/system_prompt.py", "text = data.decode().format(day=day)\n"),
]  # fmt: skip


@pytest.mark.parametrize(("rule", "rel", "body"), PLANTED)
def test_each_planted_violation_is_found(tmp_path: Path, rule: str, rel: str, body: str) -> None:
    assert _found(rule, tmp_path, rel, body) == {(rel, rule)}


def test_the_shapes_the_rows_allow(tmp_path: Path) -> None:
    good = "await claude.call_claude(route='ask', prompt_rights=fitted.prompt_rights, request=fitted, budget_ctx=c)\n"
    assert _found("prompt-rights", tmp_path, "es/api/ok.py", good) == set()
    validity = 'SQL = "SELECT 1 FROM llm_eligible_documents WHERE document_id = %s"\n'
    assert _found("prompt-builder", tmp_path, "es/db/summaries.py", validity) == set()
    assert _found("system-prompt", tmp_path, PROMPT, "Use only ids given in this request, such as [D1].\n") == set()
