"""The text forms of a tool error (Part 07 §7.10's error table; ADR-065).

A tool error is ``isError: true`` with ``structuredContent`` the problem (or, for an Ask refusal, the turn) and one text
block a model reads to correct itself. The forms are fixed; only the problem's own members fill them:

- a problem: ``Error {status} {slug}: {detail}[ Retry after {retry_after} s.]``, then, for ``invalid-request``, each
  invalid parameter and its reason (``Invalid: limit (at most 25); query (required).``);
- an Ask refusal: ``Refused ({reason}).[ {redirect}]``.

Every string here is a server template or a member §1.7 renders as such; a parameter name can be one the caller sent
(an unknown argument), as in the problem's ``invalid_params`` (class ``user``), never a value.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from es.mcp.render import inline

__all__ = ["problem_text", "refusal_text"]


def _slug(problem: Mapping[str, Any]) -> str:
    return str(problem["type"]).rsplit("/", 1)[-1]


def problem_text(problem: Mapping[str, Any]) -> str:
    """The text of a rendered problem document."""
    text = f"Error {problem['status']} {_slug(problem)}: {problem['detail']}"
    retry_after = problem.get("retry_after")
    if retry_after is not None:
        text += f" Retry after {retry_after} s."
    invalid = problem.get("invalid_params") or []
    if invalid:
        text += " Invalid: " + "; ".join(f"{inline(p['name'])} ({inline(p['reason'])})" for p in invalid) + "."
    return text


def refusal_text(reason: str, redirect: str | None) -> str:
    """The text of an Ask refusal (Part 06 §6.6): its reason, and the redirect when the turn carries one."""
    return f"Refused ({reason})." + (f" {redirect}" if redirect else "")
