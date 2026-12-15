"""Lint rows of M3.3 and M3.8: the one door to Claude (rows of the one harness, ``tests/lint/harness.py``; spec Part 06
§6.1; Part 02 §2.5; I-3). ``import-anthropic`` (M0.1) belongs with them: only ``es/llm`` imports the SDK.

- ``prompt-rights`` (REQ-A3-10, REQ-A2-04, REQ-C4-01): every use of ``call_claude`` is a direct call that names
  ``prompt_rights`` itself: no positional argument, no ``**`` expansion, no literal ``None`` or empty value, and no
  reference to the function that is not such a call (an alias or a ``partial`` would hide one). Only
  ``es/llm/client.py`` imports the SDK or names its Messages API, and only it and ``ApiServices``' wiring name the
  functions that build the SDK's client, so a call path past ``call_claude`` would have to be written in that module.
  Values are not followed: an empty list held in a variable is ``call_claude``'s own check to refuse.
  ``es/llm/evaluation.py``, evaluation's entry, may build that client and name ``messages.batches``, and nothing more.
- ``evaluation-entry`` (M3.8; I-3): no module outside ``eval/`` imports ``es.llm.evaluation``, so no product path can
  reach Claude with evaluation's key, hold a call back for a Batch or be answered by a stored reply.
- ``prompt-builder`` (REQ-B2-10): ``es/llm/builder.py`` alone reads ``llm_eligible_documents`` as text for Claude
  (``ELIGIBLE_READERS`` names the others, with why each sends nothing), alone builds a ``ClaudeRequest`` or a
  ``FittedRequest``, and imports no client; no module holds both the client and article-text SQL.
- ``system-prompt`` (REQ-C4-06): a prompt file holds no placeholder, date, year or id; a request's ``system`` value is
  built from names and constants alone; ``es/llm/system_prompt.py`` never formats what it reads.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from tests.lint.harness import Violation, _matches, _parse, _rel, imported_modules, iter_python_files, nodes
from tests.lint.reads import sql_texts

__all__ = [
    "ELIGIBLE_READERS",
    "check_evaluation_entry",
    "check_prompt_builder",
    "check_prompt_rights",
    "check_system_prompt",
]

CLIENT = "es/llm/client.py"
EVALUATION = "es/llm/evaluation.py"
BUILDER = "es/llm/builder.py"
SYSTEM_PROMPT = "es/llm/system_prompt.py"
PROMPTS = "es/llm/prompts"
ELIGIBLE_READERS = {
    BUILDER: "the prompt builder",
    "es/db/summaries.py": "the validity read of a cached summary: membership only, no text (M2.1)",
    "es/search/ask.py": "Ask's walk: membership and the causes of an exclusion only, no text (M3.5)",
    "eval/es_eval/audit.py": "the payload audit: membership only",
    "eval/es_eval/searcheval.py": "evaluation packets under Part 02 §2.10's input rule; it calls no Claude client",
}
_SDK_BUILDERS = frozenset({"claude_sdk", "sdk_over"})
_HOLDS_SDK = (CLIENT, EVALUATION, "es/api/services.py")
_SDK_CALLS = frozenset({"create", "stream", "count_tokens", "parse", "batches", "tool_runner", "thread"})
_CLIENT_MODULES = ("anthropic", "es.llm.client")
_ARTICLE_TEXT = re.compile(r"\b(llm_eligible_documents|document_texts)\b", re.I)
_REQUESTS = frozenset({"ClaudeRequest", "FittedRequest"})
_FORMATTERS = frozenset({"format", "format_map", "replace", "substitute", "safe_substitute", "join"})
_VOLATILE = (
    ("a placeholder", re.compile(r"[{}$]|%\(|%[sd]\b")),
    ("a date or a year", re.compile(r"\b(?:19|20)\d{2}\b")),
    ("an id", re.compile(r"\b(?:doc|esk|req|msg|turn)_|[0-9a-f]{8}-[0-9a-f]{4}|\b[0-9a-f]{16,}\b", re.I)),
)


def _trees(root: Path) -> Iterator[tuple[Path, str, ast.Module]]:
    for path in iter_python_files(root, "es", "eval"):
        tree, _error = _parse(root, path)
        if tree is not None:
            yield path, _rel(root, path), tree


def _name(node: ast.expr) -> str | None:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None


def _rights_fault(call: ast.Call) -> str | None:
    if call.args or any(k.arg is None for k in call.keywords):
        return "call_claude takes named arguments only, so that prompt_rights is visible at the call"
    rights = next((k.value for k in call.keywords if k.arg == "prompt_rights"), None)
    if rights is None:
        return "call_claude without prompt_rights"
    empty = isinstance(rights, ast.List | ast.Tuple) and not rights.elts
    if empty or (isinstance(rights, ast.Constant) and rights.value is None):
        return "call_claude with an empty prompt_rights"
    return None


def check_prompt_rights(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for _path, rel, tree in _trees(root):
        called: set[int] = set()
        if rel != CLIENT:
            for line, module in imported_modules(tree):
                if _matches(module, ("anthropic",)):
                    found.append(Violation(rel, line, "prompt-rights", f"imports the SDK; only {CLIENT} holds it"))
        for node in nodes(tree):
            if isinstance(node, ast.Call) and _name(node.func) == "call_claude":
                called.add(id(node.func))
                if fault := _rights_fault(node):
                    found.append(Violation(rel, node.lineno, "prompt-rights", fault))
        for node in nodes(tree):
            if isinstance(node, ast.Attribute | ast.Name) and _name(node) == "call_claude" and id(node) not in called:
                found.append(Violation(rel, node.lineno, "prompt-rights", "call_claude used other than by calling it"))
            if rel not in _HOLDS_SDK and isinstance(node, ast.Attribute | ast.Name) and _name(node) in _SDK_BUILDERS:
                found.append(Violation(rel, node.lineno, "prompt-rights", f"{_name(node)}: only {CLIENT} uses the SDK"))
            if (
                rel != CLIENT
                and isinstance(node, ast.Attribute)
                and node.attr in _SDK_CALLS
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "messages"
                and (rel, node.attr) != (EVALUATION, "batches")
            ):
                found.append(
                    Violation(rel, node.lineno, "prompt-rights", f"messages.{node.attr}: only {CLIENT} calls the SDK")
                )
    return found


def check_evaluation_entry(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for _path, rel, tree in _trees(root):
        if rel.startswith("eval/"):
            continue
        lines = {line for line, module in imported_modules(tree) if _matches(module, ("es.llm.evaluation",))}
        for node in nodes(tree):  # a relative import, which imported_modules leaves out
            if isinstance(node, ast.ImportFrom) and node.level:
                names = {(node.module or "").rpartition(".")[2], *(a.name for a in node.names)}
                lines |= {node.lineno} if "evaluation" in names else set()
        found += [Violation(rel, n, "evaluation-entry", "only eval/ imports es.llm.evaluation") for n in sorted(lines)]
    return found


def check_prompt_builder(root: Path) -> list[Violation]:
    found: list[Violation] = []

    def flag(rel: str, line: int, message: str) -> None:
        found.append(Violation(rel, line, "prompt-builder", message))

    for path, rel, tree in _trees(root):
        text_lines = [(line, m.group(1)) for line, sql in sql_texts(root, path) if (m := _ARTICLE_TEXT.search(sql))]
        client = next((line for line, module in imported_modules(tree) if _matches(module, _CLIENT_MODULES)), None)
        if client is not None and (text_lines or rel == BUILDER):
            flag(rel, client, "holds the Claude client together with article text")
        for line, relation in text_lines:
            if relation.lower() == "llm_eligible_documents" and rel not in ELIGIBLE_READERS:
                flag(rel, line, f"reads llm_eligible_documents; only {BUILDER} reads text for a prompt")
        if rel == BUILDER:
            continue
        for node in nodes(tree):
            if isinstance(node, ast.Call) and _name(node.func) in _REQUESTS:
                flag(rel, node.lineno, f"builds a {_name(node.func)}; only {BUILDER} does")
    return found


def _system_values(tree: ast.Module) -> Iterator[ast.expr]:
    """Every value given for a request's ``system``: a dict entry, a keyword or a subscript assignment."""
    for node in nodes(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "system":
                    yield value
        elif isinstance(node, ast.keyword) and node.arg == "system":
            yield node.value
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Subscript)
                    and isinstance(target.slice, ast.Constant)
                    and target.slice.value == "system"
                ):
                    yield node.value


def check_system_prompt(root: Path) -> list[Violation]:
    found: list[Violation] = []
    prompts = root / PROMPTS
    for path in sorted(prompts.glob("*")) if prompts.is_dir() else []:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for what, pattern in _VOLATILE:
                if pattern.search(line):
                    found.append(Violation(_rel(root, path), number, "system-prompt", f"the prompt holds {what}"))
    for path in iter_python_files(root, "es/llm"):
        rel = _rel(root, path)
        tree, _error = _parse(root, path)
        if tree is None:
            continue
        for value in _system_values(tree):
            if any(isinstance(n, ast.JoinedStr | ast.BinOp | ast.Call) for n in ast.walk(value)):
                found.append(Violation(rel, value.lineno, "system-prompt", "the system value is computed, not read"))
        if rel == SYSTEM_PROMPT:
            for node in nodes(tree):
                if isinstance(node, ast.Call) and _name(node.func) in _FORMATTERS:
                    found.append(Violation(rel, node.lineno, "system-prompt", "the prompt text is sent as read"))
    return found
