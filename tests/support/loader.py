"""Load a standalone script (ops/ci/*.py) as a module for testing, without making ops/ a package."""

from __future__ import annotations

import importlib.util
import sys
from types import ModuleType

from tests.support.pins import REPO_ROOT


def load_script(rel_path: str) -> ModuleType:
    path = REPO_ROOT / rel_path
    name = "es_script_" + path.stem
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, rel_path
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(module)
    return module
