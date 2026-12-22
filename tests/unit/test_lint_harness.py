"""The one lint harness (spec §11.3 rule table): each rule passes on the tree and fails on a planted violation."""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path

import pytest

from tests.lint import harness
from tests.lint.__main__ import main as lint_main
from tests.support.pins import REPO_ROOT


def plant(root: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body), encoding="utf-8")
    return root


def rules_hit(violations: list[harness.Violation]) -> set[tuple[str, str]]:
    return {(v.rule, v.path) for v in violations}


SECTION_11_3_ROWS = ("import-anthropic", "import-eval-vendors", "import-ingest", "clock", "layout")


def test_rule_table_has_every_section_11_3_row() -> None:
    """Every §11.3 lint row is a rule; later tickets add rows of their own (M0.2: migration, config-readers)."""
    ids = [r.id for r in harness.RULES]
    assert len(ids) == len(set(ids))
    assert set(SECTION_11_3_ROWS) <= set(ids)


def test_the_tree_is_clean() -> None:
    assert harness.run(REPO_ROOT) == []


def test_a_run_shares_its_trees_between_rules_and_keeps_none(tmp_path: Path) -> None:
    """Sharing changes no finding, and the next run reads the files again (ADR-050)."""
    planted = tmp_path / "es" / "search" / "x.py"
    planted.parent.mkdir(parents=True)
    planted.write_text("import anthropic\nimport openai\nimport time\nNOW = time.time()\nHIT = 'ts_rank_cd(a, b)'\n")
    alone = sorted({violation for rule in harness.RULES for violation in rule.check(tmp_path)})
    assert len({violation.rule for violation in alone}) >= 3
    assert harness.run(tmp_path) == alone
    planted.write_text("")
    assert not {v.rule for v in harness.run(tmp_path)} & {"import-anthropic", "import-eval-vendors", "clock"}
    assert harness._TREES.get() is None


# ---- import rows -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "source", "hit"),
    [
        ("es/search/rerank.py", "import anthropic\n", True),
        ("es/api/app.py", "from anthropic import Anthropic\n", True),
        ("es/shell/x.py", "import anthropic.types as t\n", True),
        ("eval/es_eval/judge.py", "from anthropic.types import Message\n", True),
        ("es/worker/x.py", "import importlib\nimportlib.import_module('anthropic')\n", True),
        ("es/worker/y.py", "def f():\n    return __import__('anthropic')\n", True),
        ("es/llm/client.py", "import anthropic\n", False),
        ("es/llm/stream/events.py", "from anthropic import types\n", False),
        ("es/search/x.py", "import anthropic_tools\n", False),
        ("tests/fakes/claude.py", "import anthropic\n", False),
        ("ops/capper/main.py", "import anthropic\n", True),
    ],
)
def test_anthropic_row(tmp_path: Path, path: str, source: str, hit: bool) -> None:
    plant(tmp_path, {path: source})
    found = harness.check_anthropic(tmp_path)
    assert (("import-anthropic", path) in rules_hit(found)) is hit


@pytest.mark.parametrize(
    ("path", "source", "hit"),
    [
        ("es/llm/client.py", "import openai\n", True),
        ("es/search/x.py", "from google import genai\n", True),
        ("es/search/y.py", "import google.genai\n", True),
        ("es/search/z.py", "from google.genai import types\n", True),
        ("tests/unit/test_x.py", "import openai\n", True),
        ("ops/capper/main.py", "from openai import OpenAI\n", True),
        ("eval/es_eval/judges/openai_judge.py", "import openai\n", False),
        # Google's SDK is refused everywhere, eval/ included (Q-104): one rule id, two checks.
        ("eval/es_eval/judges/gemini_judge.py", "from google import genai\n", True),
        ("eval/es_eval/x.py", "import google.generativeai as genai\n", True),
        ("tests/unit/test_y.py", 'importlib.import_module("google.genai")\n', True),
        ("es/vendors/x.py", "from google import auth\n", False),
        ("es/vendors/y.py", "import openai_compat_shim\n", False),
    ],
)
def test_eval_vendor_row(tmp_path: Path, path: str, source: str, hit: bool) -> None:
    plant(tmp_path, {path: source})
    found = harness.check_eval_vendors(tmp_path)
    assert (("import-eval-vendors", path) in rules_hit(found)) is hit


@pytest.mark.parametrize(
    ("path", "source", "hit"),
    [
        ("es/ingest/canon.py", "import warcio\n", True),
        ("es/ingest/admission.py", "from warcio.archiveiterator import ArchiveIterator\n", True),
        ("es/ingest/rights.py", "from lxml import etree\n", True),
        ("es/ingest/sub/dedup.py", "import lxml.html\n", True),
        ("es/sources/ccnews/reader.py", "import warcio\nfrom lxml import etree\n", False),
        ("es/extract/parse.py", "from lxml import html\n", False),
    ],
)
def test_ingest_row(tmp_path: Path, path: str, source: str, hit: bool) -> None:
    plant(tmp_path, {path: source})
    found = harness.check_ingest(tmp_path)
    assert (("import-ingest", path) in rules_hit(found)) is hit


def test_relative_imports_are_not_third_party() -> None:
    tree = ast.parse("from . import anthropic\nfrom .openai import x\n")
    assert list(harness.imported_modules(tree)) == []


def test_unparseable_file_is_a_violation_not_a_crash(tmp_path: Path) -> None:
    plant(tmp_path, {"es/search/broken.py": "def (:\n"})
    assert {v.rule for v in harness.check_anthropic(tmp_path)} == {"parse"}


# ---- clock lint ----------------------------------------------------------------------------------------------------

BANNED_SNIPPETS = [
    "import datetime\nx = datetime.datetime.now()\n",
    "import datetime\nx = datetime.datetime.utcnow()\n",
    "import datetime\nx = datetime.datetime.today()\n",
    "import datetime\nx = datetime.date.today()\n",
    "from datetime import datetime\nx = datetime.now()\n",
    "from datetime import datetime\nx = datetime.utcnow()\n",
    "from datetime import datetime\nx = datetime.today()\n",
    "from datetime import date\nx = date.today()\n",
    "from datetime import datetime as D\nx = D.now()\n",
    "import datetime as dt\nx = dt.date.today()\n",
    "import time\nx = time.time()\n",
    "import time\nx = time.time_ns()\n",
    "import time as t\nx = t.time()\n",
    "from time import time\n",
    "from time import time_ns as ns\n",
    "from dataclasses import field\nf = field(default_factory=datetime.now)\n",  # unresolved base, as §11.3 spells it
    "def f(clock):\n    import time\n    return time.time()\n",
    # kin (REQ-E1-21): reads §11.3's list does not name
    "import uuid\nx = uuid.uuid7()\n",
    "import uuid\nx = uuid.uuid1()\n",
    "from uuid import uuid7\n",
    "import time\nx = time.gmtime()\n",
    "import time\nx = time.localtime()\n",
    "import time\nx = time.ctime()\n",
    "import time\nx = time.asctime()\n",
    "import time\nx = time.strftime('%Y')\n",
    "from time import localtime\nx = localtime()\n",
    "import time\nx = time.clock_gettime(time.CLOCK_REALTIME)\n",
    "from time import CLOCK_REALTIME, clock_gettime_ns\nx = clock_gettime_ns(CLOCK_REALTIME)\n",
]


@pytest.mark.parametrize("source", BANNED_SNIPPETS)
def test_clock_lint_rejects_each_wall_clock_read(tmp_path: Path, source: str) -> None:
    plant(tmp_path, {"es/worker/jobs.py": source})
    found = harness.check_clock(tmp_path)
    assert found, source
    assert {v.rule for v in found} == {"clock"}


@pytest.mark.parametrize(
    "source",
    [
        "import time\nstart = time.monotonic()\n",
        "import time\nstart = time.monotonic_ns()\ntime.sleep(0)\n",
        "from datetime import UTC, datetime\nx = datetime.fromtimestamp(0, UTC)\n",
        "from datetime import datetime\ndef f(clock) -> datetime:\n    return clock.now()\n",
        "class A:\n    def now(self):\n        return self.clock.now()\n",
        "import time\nx = time.gmtime(0)\ny = time.strftime('%Y', time.gmtime(0))\n",
        "import time\nx = time.clock_gettime(time.CLOCK_MONOTONIC)\n",
        "import uuid\nx = uuid.uuid4()\n",
    ],
)
def test_clock_lint_allows_monotonic_and_clock_objects(tmp_path: Path, source: str) -> None:
    plant(tmp_path, {"es/worker/jobs.py": source})
    assert harness.check_clock(tmp_path) == []


def test_clock_lint_exempts_es_clock_and_scopes_to_es(tmp_path: Path) -> None:
    plant(
        tmp_path,
        {
            "es/clock.py": "from datetime import UTC, datetime\nx = datetime.now(UTC)\n",
            "tests/unit/test_x.py": "import time\nx = time.time()\n",
            "ops/ci/minutes.py": "from datetime import datetime\nx = datetime.now()\n",
        },
    )
    assert harness.check_clock(tmp_path) == []


def test_clock_lint_reports_file_and_line(tmp_path: Path) -> None:
    plant(tmp_path, {"es/search/recency.py": "import time\n\n\nx = time.time()\n"})
    (violation,) = harness.check_clock(tmp_path)
    assert (violation.path, violation.line, violation.rule) == ("es/search/recency.py", 4, "clock")
    assert str(violation).startswith("es/search/recency.py:4: [clock]")


# ---- layout --------------------------------------------------------------------------------------------------------


def minimal_tree(root: Path) -> Path:
    files = {p: "" for p in harness.REQUIRED_PATHS if p != "tests"}
    files["tests/__init__.py"] = ""
    files["es/worker/__init__.py"] = ""
    files["es/db/__init__.py"] = ""
    files["es/db/migrations/0001_init.sql"] = ""
    files["config/policy_defaults.toml"] = "display_publisher_description = false\n"  # the blurb-default row (M1.3)
    files["docs/spec_src/11_build-ladder.md"] = "## 11.11 Map\n\nE-6 (sign-in) and E-7 (keys).\n"  # merge-keys (M4b.2)
    return plant(root, files)


def test_layout_passes_on_a_minimal_tree(tmp_path: Path) -> None:
    assert harness.check_layout(minimal_tree(tmp_path)) == []


@pytest.mark.parametrize(
    ("planted", "path"),
    [
        ({"eval/__init__.py": ""}, "eval/__init__.py"),  # a top-level `eval` package shadows the built-in
        ({"eval.py": ""}, "eval.py"),
        ({"eval/loose.py": ""}, "eval/loose.py"),
        ({"eval/harness/__init__.py": ""}, "eval/harness"),
        ({"src/es/__init__.py": ""}, "src"),
        ({"es/frontend/__init__.py": ""}, "es/frontend"),
        ({"es/search/helpers/util.py": ""}, "es/search/helpers"),
        ({"es/settings.py": ""}, "es/settings.py"),
        ({"tests/integration/test_x.py": ""}, "tests/integration"),
    ],
)
def test_layout_fails_on_a_planted_deviation(tmp_path: Path, planted: dict[str, str], path: str) -> None:
    minimal_tree(tmp_path)
    plant(tmp_path, planted)
    assert ("layout", path) in rules_hit(harness.check_layout(tmp_path))


@pytest.mark.parametrize("missing", ["es/clock.py", "uv.lock", "docker/db/Dockerfile", ".github/workflows/ci.yml"])
def test_layout_fails_when_a_required_path_is_missing(tmp_path: Path, missing: str) -> None:
    minimal_tree(tmp_path)
    (tmp_path / missing).unlink()
    assert ("layout", missing) in rules_hit(harness.check_layout(tmp_path))


# ---- the harness entry point ---------------------------------------------------------------------------------------


def test_entry_point_exits_1_on_a_violation_and_0_when_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    minimal_tree(tmp_path)
    assert lint_main(["--root", str(tmp_path)]) == 0
    plant(tmp_path, {"es/worker/jobs.py": "import time\nx = time.time()\n"})
    assert lint_main(["--root", str(tmp_path)]) == 1
    assert "es/worker/jobs.py:2: [clock]" in capsys.readouterr().out
    assert lint_main(["--root", str(tmp_path), "--rule", "layout"]) == 0
