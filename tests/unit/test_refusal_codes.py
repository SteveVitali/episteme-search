"""Every refusal code of the real-client rule is classified (D-M4c.10-10; ADR-087): ``RealClientRefusedError`` and
each subclass carry a ``code`` that is in exactly one of ``CONFIGURATION_REFUSALS`` (a client disabled on purpose; the
worker's ``jobs-failed`` count leaves its failed jobs out) and ``FAULT_REFUSALS`` (still counted). A new subclass in
``es/`` with an unclassified code fails here, so a new client cannot be forgotten."""

from __future__ import annotations

import ast
import importlib

from es.vendors.factory import CONFIGURATION_REFUSALS, FAULT_REFUSALS, RealClientRefusedError
from tests.support.pins import REPO_ROOT


def _subclasses_in_source() -> dict[str, str]:
    """``{class name: module}`` for every class under ``es/`` deriving, by name, from ``RealClientRefusedError``."""
    bases: dict[str, tuple[str, set[str]]] = {}
    for path in (REPO_ROOT / "es").rglob("*.py"):
        module = ".".join(path.relative_to(REPO_ROOT).with_suffix("").parts)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                names = {b.id if isinstance(b, ast.Name) else b.attr for b in node.bases
                         if isinstance(b, ast.Name | ast.Attribute)}  # fmt: skip
                bases[node.name] = (module, names)
    found = {"RealClientRefusedError"}
    while True:
        more = {name for name, (_, names) in bases.items() if names & found} - found
        if not more:
            return {name: bases[name][0] for name in found}
        found |= more


def _runtime_subclasses(cls: type[RealClientRefusedError]) -> set[type[RealClientRefusedError]]:
    out = {cls}
    sub: type[RealClientRefusedError]
    for sub in cls.__subclasses__():
        out |= _runtime_subclasses(sub)
    return out


def test_every_refusal_code_is_classified_exactly_once() -> None:
    in_source = _subclasses_in_source()
    for module in set(in_source.values()):
        importlib.import_module(module)
    classes = {c for c in _runtime_subclasses(RealClientRefusedError) if c.__module__.startswith("es.")}
    assert {c.__name__ for c in classes} == set(in_source)  # the walk saw every class the source defines
    assert not CONFIGURATION_REFUSALS & FAULT_REFUSALS
    codes = {c.__qualname__: c.code for c in classes}
    assert all(code in CONFIGURATION_REFUSALS | FAULT_REFUSALS for code in codes.values()), codes
    assert codes["RealClientRefusedError"] in FAULT_REFUSALS  # a missing secret file is a fault: it still counts
    assert {"ccnews_client_disabled"} == CONFIGURATION_REFUSALS  # grows only by an ADR line (ADR-087)
