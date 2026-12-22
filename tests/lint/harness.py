"""The one lint harness (spec §11.3 rule table; ADR-002).

Every static rule of §11.3 that a machine checks is a row of ``RULES``. Later rules (the migration lint of
REQ-D1-20, the policy-write lint, ...) are added here as new rows, never as a second harness. Run it with
``make lint`` or ``python -m tests.lint``; the ``test`` job runs it as a step.

Each rule takes the repository root and returns its violations, so a test can plant a violation in a
temporary tree and see the rule fail.
"""

from __future__ import annotations

import ast
import subprocess
from collections.abc import Callable, Iterable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

# Directories never scanned: tooling state, caches and the documentation tree (no product Python lives there).
_SKIP_DIRS = frozenset(
    {".git", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "node_modules", "docs"}
)


@dataclass(frozen=True, order=True)
class Violation:
    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.message}"


@dataclass(frozen=True)
class Rule:
    id: str
    detail: str
    check: Callable[[Path], list[Violation]]


# --------------------------------------------------------------------------------------------------------------
# Walking and parsing


def iter_python_files(root: Path, *subdirs: str) -> Iterator[Path]:
    """Python files under ``root`` (or under the given subdirectories of it), skipping tool state."""
    bases = [root / s for s in subdirs] if subdirs else [root]
    for base in bases:
        if not base.exists():
            continue
        if base.is_file():
            if base.suffix == ".py":
                yield base
            continue
        for path in sorted(base.rglob("*.py")):
            rel_parts = path.relative_to(root).parts
            if any(part in _SKIP_DIRS for part in rel_parts[:-1]):
                continue
            yield path


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


type _Parsed = tuple[ast.Module | None, Violation | None]


class _Trees:
    """One ``run``'s syntax trees and their nodes: some thirty rules read the same files, and walking a tree costs more
    than parsing it (ADR-050). No rule changes a tree. Outside a ``run`` nothing is kept."""

    def __init__(self) -> None:
        self.parsed: dict[Path, _Parsed] = {}
        self.nodes: dict[ast.AST, tuple[ast.AST, ...]] = {}


_TREES: ContextVar[_Trees | None] = ContextVar("_TREES", default=None)


def _parse(root: Path, path: Path) -> _Parsed:
    trees = _TREES.get()
    if trees is not None and path in trees.parsed:
        return trees.parsed[path]
    parsed: _Parsed
    try:
        parsed = ast.parse(path.read_text(encoding="utf-8"), filename=str(path)), None
    except SyntaxError as exc:
        parsed = None, Violation(_rel(root, path), exc.lineno or 0, "parse", f"cannot parse: {exc.msg}")
    if trees is not None:
        trees.parsed[path] = parsed
    return parsed


def nodes(tree: ast.AST) -> Iterable[ast.AST]:
    """``ast.walk(tree)`` for a file's whole tree, walked once in a ``run``."""
    trees = _TREES.get()
    if trees is None:
        return ast.walk(tree)
    if tree not in trees.nodes:
        trees.nodes[tree] = tuple(ast.walk(tree))
    return trees.nodes[tree]


def imported_modules(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Every absolute module a file imports, with its line: ``import a.b``, ``from a import b`` (as ``a`` and
    ``a.b``), and ``importlib.import_module("a")`` / ``__import__("a")`` with a literal name."""
    for node in nodes(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module:
                continue  # a relative import stays inside the package
            yield node.lineno, node.module
            for alias in node.names:
                yield node.lineno, f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Call) and node.args:
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
            first = node.args[0]
            if (
                name in {"import_module", "__import__"}
                and isinstance(first, ast.Constant)
                and isinstance(first.value, str)
            ):
                yield node.lineno, first.value


def _matches(module: str, targets: Iterable[str]) -> str | None:
    for target in targets:
        if module == target or module.startswith(target + "."):
            return target
    return None


def _import_rule(
    rule_id: str,
    targets: tuple[str, ...],
    scope: Callable[[Path], Iterable[Path]],
    allowed: Callable[[str], bool],
    why: str,
) -> Callable[[Path], list[Violation]]:
    def check(root: Path) -> list[Violation]:
        found: list[Violation] = []
        for path in scope(root):
            rel = _rel(root, path)
            if allowed(rel):
                continue
            tree, error = _parse(root, path)
            if error:
                found.append(error)
                continue
            assert tree is not None
            seen: set[tuple[int, str]] = set()
            for line, module in imported_modules(tree):
                target = _matches(module, targets)
                if target and (line, target) not in seen:
                    seen.add((line, target))
                    found.append(Violation(rel, line, rule_id, f"imports {target}: {why}"))
        return found

    return check


# --------------------------------------------------------------------------------------------------------------
# Rule: the three import rows of §11.3


def _outside_tests(root: Path) -> Iterator[Path]:
    """Every Python file but the tests (a fake may use an SDK's types; tests never ship)."""
    for path in iter_python_files(root):
        if _rel(root, path).split("/", 1)[0] != "tests":
            yield path


def _everything(root: Path) -> Iterator[Path]:
    yield from iter_python_files(root)


check_anthropic = _import_rule(
    "import-anthropic",
    ("anthropic",),
    _outside_tests,
    lambda rel: rel.startswith("es/llm/"),
    "only es/llm imports anthropic; evaluation reaches Claude through it (spec §11.3; I-3)",
)

_check_openai = _import_rule(
    "import-eval-vendors",
    ("openai",),
    _everything,
    lambda rel: rel.startswith("eval/"),
    "openai is imported only under eval/ (spec §11.3; REQ-D3-08, REQ-F3-17)",
)
_check_google_sdk = _import_rule(
    "import-eval-vendors",
    ("google.genai", "google.generativeai"),
    _everything,
    lambda rel: False,
    "Google's SDK is imported nowhere, eval/ included: Google is not called (Q-104; spec §10.15, §11.3)",
)


def check_eval_vendors(root: Path) -> list[Violation]:
    """One rule id, two checks: ``openai`` only under ``eval/``; Google's SDK nowhere (Q-104)."""
    return _check_openai(root) + _check_google_sdk(root)


check_ingest = _import_rule(
    "import-ingest",
    ("warcio", "lxml"),
    lambda root: iter_python_files(root, "es/ingest"),
    lambda rel: False,
    "es/ingest imports neither warcio nor lxml; pipeline stages take only Observations (spec §11.3; Part 03 §3.12)",
)


# --------------------------------------------------------------------------------------------------------------
# Rule: the clock lint of §11.3


CLOCK_MODULE = "es/clock.py"
# The wall-clock reads §11.3 lists, by fully qualified name. ``time.monotonic`` is deliberately absent.
BANNED_CLOCK_NAMES = frozenset(
    {
        "datetime.datetime.now",
        "datetime.datetime.utcnow",
        "datetime.datetime.today",
        "datetime.date.today",
        "time.time",
        "time.time_ns",
    }
)
# Their kin (REQ-E1-21): reads the list does not name. Always a wall-clock read:
KIN_ALWAYS = frozenset({"uuid.uuid1", "uuid.uuid7"})
# A wall-clock read when called without a time argument (the argument count at which they read the clock):
KIN_WITHOUT_TIME_ARG = {"time.gmtime": 0, "time.localtime": 0, "time.ctime": 0, "time.asctime": 0, "time.strftime": 1}
# A wall-clock read when asked for a wall clock:
KIN_CLOCK_IDS = frozenset({"time.clock_gettime", "time.clock_gettime_ns"})
_WALL_CLOCK_IDS = frozenset({"CLOCK_REALTIME", "CLOCK_TAI", "CLOCK_REALTIME_COARSE"})
# The same reads as §11.3 spells them, caught even when the base name was not imported in the file.
_BANNED_SPELLINGS = frozenset(
    {"datetime.now", "datetime.utcnow", "datetime.today", "date.today", "time.time", "time.time_ns"}
)


def _dotted(node: ast.expr) -> list[str] | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return parts[::-1]
    return None


def _qualify(node: ast.expr, aliases: dict[str, str]) -> tuple[str, str, bool] | None:
    """(as written, fully qualified, base resolved) for a dotted name expression."""
    parts = _dotted(node)
    if not parts:
        return None
    spelled = ".".join(parts)
    base = aliases.get(parts[0])
    return spelled, (".".join([base, *parts[1:]]) if base else spelled), base is not None


def _import_aliases(tree: ast.Module, rel: str, found: list[Violation]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in nodes(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                qualified = f"{node.module}.{alias.name}"
                aliases[alias.asname or alias.name] = qualified
                if qualified in BANNED_CLOCK_NAMES or qualified in KIN_ALWAYS:
                    found.append(
                        Violation(
                            rel, node.lineno, "clock", f"imports {qualified}; only es/clock.py reads the wall clock"
                        )
                    )
    return aliases


def _kin_call(node: ast.Call, qualified: str, aliases: dict[str, str]) -> bool:
    if qualified in KIN_ALWAYS:
        return True
    if qualified in KIN_WITHOUT_TIME_ARG:
        return len(node.args) <= KIN_WITHOUT_TIME_ARG[qualified] and not node.keywords
    if qualified in KIN_CLOCK_IDS and node.args:
        clock_id = _qualify(node.args[0], aliases)
        return clock_id is not None and clock_id[1].rsplit(".", 1)[-1] in _WALL_CLOCK_IDS
    return False


def clock_violations(tree: ast.Module, rel: str) -> list[Violation]:
    found: list[Violation] = []
    aliases = _import_aliases(tree, rel, found)

    def flag(line: int, spelled: str) -> None:
        found.append(
            Violation(
                rel, line, "clock", f"reads the wall clock ({spelled}); take an es.clock.Clock instead (§11.3; I-12)"
            )
        )

    for node in nodes(tree):
        if isinstance(node, ast.Attribute):
            names = _qualify(node, aliases)
            if names:
                spelled, qualified, resolved = names
                if qualified in BANNED_CLOCK_NAMES or (not resolved and spelled in _BANNED_SPELLINGS):
                    flag(node.lineno, spelled)
        if isinstance(node, ast.Call):
            names = _qualify(node.func, aliases)
            if names and _kin_call(node, names[1], aliases):
                flag(node.lineno, names[0])
    return found


def check_clock(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in iter_python_files(root, "es"):
        rel = _rel(root, path)
        if rel == CLOCK_MODULE:
            continue
        tree, error = _parse(root, path)
        if error:
            found.append(error)
            continue
        assert tree is not None
        found.extend(clock_violations(tree, rel))
    return sorted(set(found))


# --------------------------------------------------------------------------------------------------------------
# Rule: the layout of §11.3 (the layout test)

# Paths that must exist from M0.1 on.
REQUIRED_PATHS = (
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "Makefile",
    "Dockerfile",
    "compose.yaml",
    "compose.prod.yaml",
    "docker/db/Dockerfile",
    "es/__init__.py",
    "es/clock.py",
    "eval/es_eval/__init__.py",
    "tests",
    "ops/postgresql.conf",
    ".github/workflows/ci.yml",
    ".github/workflows/images.yml",
    ".github/workflows/nightly.yml",
)

# The top level of §11.3's tree, plus the repository's own files.
ALLOWED_TOP_LEVEL = frozenset(
    {
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "Makefile",
        "Dockerfile",
        ".dockerignore",
        "compose.yaml",
        "compose.prod.yaml",
        "docker",
        "es",
        "config",
        "data",
        "legal",
        "docs",
        "eval",
        "tests",
        "ops",
        ".github",
        ".gitignore",
        "README.md",
        "CHANGELOG.md",  # Part 08 §8.8: /changelog and its Atom feed are built from it (M4b.3)
        "AGENTS.md",
        "CLAUDE.md",
        "LICENSE",
        "NOTICE",
        "SECURITY.md",
        "CONTRIBUTING.md",
        ".gitleaks.toml",
    }
)

# §11.3's es/ tree. Every entry is a package except the files listed.
ALLOWED_ES_PACKAGES = frozenset(
    {
        "config", "db", "domain", "registry", "sources", "ingest", "search", "guard", "llm", "vendors",
        "monitors", "mcp", "shell", "api", "console", "worker", "extract", "ops", "obs",
    }
)  # fmt: skip
ALLOWED_ES_FILES = frozenset({"__init__.py", "clock.py", "ids.py", "py.typed"})
# Directories under es/ that hold data rather than Python (no __init__.py).
DATA_DIRS = frozenset(
    {"es/db/migrations", "es/llm/prompts", "es/llm/cue_lists", "es/console/static", "es/console/templates"}
)

# §11.3's tests/ tree, plus lint/ (this harness), support/ (the socket guard and shared helpers),
# network/ (the only home of `network` tests, spec §11.4.3) and images/ (the image tests of `images`).
ALLOWED_TESTS_DIRS = frozenset(
    {"unit", "db", "pipeline", "contract", "canary", "fixtures", "fakes", "lint", "support", "network", "images"}
)


def _git_ignored(root: Path, names: list[str]) -> set[str]:
    if not names or not (root / ".git").exists():
        return set()
    try:
        proc = subprocess.run(
            ["git", "check-ignore", "--stdin"],
            cwd=root,
            input="\n".join(names),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return set()
    return set(proc.stdout.split())


def _visible_children(root: Path, directory: Path) -> list[Path]:
    """Entries of ``directory`` that are not hidden tool state and not git-ignored."""
    children = [
        p
        for p in directory.iterdir()
        if p.name not in _SKIP_DIRS - {"docs"} and not (p.name.startswith(".") and p.name not in ALLOWED_TOP_LEVEL)
    ]
    ignored = _git_ignored(root, [_rel(root, p) + ("/" if p.is_dir() else "") for p in children])
    return sorted(p for p in children if _rel(root, p) + ("/" if p.is_dir() else "") not in ignored)


def _layout(path: str, message: str) -> Violation:
    return Violation(path, 0, "layout", message)


def _layout_top(root: Path) -> Iterator[Violation]:
    for required in REQUIRED_PATHS:
        if not (root / required).exists():
            yield _layout(required, "missing: §11.3's tree requires it")
    for entry in _visible_children(root, root):
        if entry.name not in ALLOWED_TOP_LEVEL:
            yield _layout(entry.name, "not in §11.3's top-level tree")


def _layout_eval(root: Path) -> Iterator[Violation]:
    """The evaluation package is es_eval under eval/, so nothing shadows the built-in eval (§11.3 "Name")."""
    for shadow in ("eval.py", "eval/__init__.py", "es/eval.py", "es/eval", "eval/eval.py", "eval/eval"):
        if (root / shadow).exists():
            yield _layout(shadow, "shadows the built-in eval; the evaluation package is eval/es_eval")
    eval_dir = root / "eval"
    if not eval_dir.is_dir():
        return
    for entry in _visible_children(root, eval_dir):
        if entry.suffix == ".py":
            yield _layout(_rel(root, entry), "eval/ holds the es_eval package, not loose modules")
        elif entry.is_dir() and (entry / "__init__.py").exists() and entry.name != "es_eval":
            yield _layout(_rel(root, entry), "the only package under eval/ is es_eval")


def _layout_es(root: Path) -> Iterator[Violation]:
    es_dir = root / "es"
    if not es_dir.is_dir():
        return
    for entry in _visible_children(root, es_dir):
        if entry.is_dir() and entry.name not in ALLOWED_ES_PACKAGES:
            yield _layout(_rel(root, entry), "not a package of §11.3's es/ tree")
        elif entry.is_file() and entry.name not in ALLOWED_ES_FILES:
            yield _layout(_rel(root, entry), "not a module of §11.3's es/ tree")
    for directory in sorted(p for p in es_dir.rglob("*") if p.is_dir()):
        rel = _rel(root, directory)
        if directory.name in _SKIP_DIRS or any(rel == d or rel.startswith(d + "/") for d in DATA_DIRS):
            continue
        if not (directory / "__init__.py").exists():
            yield _layout(rel, "a directory under es/ is a package (add __init__.py) or a listed data directory")


def _layout_tests(root: Path) -> Iterator[Violation]:
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return
    for entry in _visible_children(root, tests_dir):
        if entry.is_dir() and entry.name not in ALLOWED_TESTS_DIRS:
            yield _layout(_rel(root, entry), "not a directory of §11.3's tests/ tree")


def check_layout(root: Path) -> list[Violation]:
    return [*_layout_top(root), *_layout_eval(root), *_layout_es(root), *_layout_tests(root)]


# --------------------------------------------------------------------------------------------------------------
# Rule: the migration lint (REQ-D1-20; tests/lint/migrations.py)


def check_migration_files(root: Path) -> list[Violation]:
    from tests.lint.migrations import lint_tree

    return [Violation(rel, f.line, "migration", f.message) for rel, f in lint_tree(root)]


# --------------------------------------------------------------------------------------------------------------
# Rules: the evaluation text bound and the key grep (REQ-D3-02, REQ-D3-08, REQ-F3-17; tests/lint/evaluation.py)


def check_eval_text(root: Path) -> list[Violation]:
    from tests.lint.evaluation import check_eval_text as check

    return check(root)


def check_eval_keys(root: Path) -> list[Violation]:
    from tests.lint.evaluation import check_eval_keys as check

    return check(root)


# --------------------------------------------------------------------------------------------------------------
# Rule: one reader per configuration file (manifest Shared decisions, M0.2: one loader, no second copy)

# Each file under config/ that the product reads, and the one module that opens it. Tests may read the files.
CONFIG_READERS = {
    "quotas.toml": "es/config/quotas.py",
    "policy_defaults.toml": "es/config/policy.py",
    "policy_rulings.toml": "es/config/policy.py",
    "url_canon.toml": "es/config/url_canon.py",
    "dedup.toml": "es/config/dedup.py",
    "edge.toml": "es/config/edge.py",
    "search.toml": "es/config/search.py",
    "prices.toml": "es/config/prices.py",
    "llm.toml": "es/config/llm.py",
    "brand.toml": "es/config/brand.py",
    "metering.toml": "es/config/metering.py",
    "store_table.toml": "es/config/store_table.py",
}


def _walk(root: Path) -> Iterator[Path]:
    """Every file under ``root``, pruning tool state and docs/ before descending (``.venv`` is never walked)."""
    for directory, dirs, files in root.walk():
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(files):
            yield directory / name


def _string_literals(tree: ast.Module) -> Iterator[tuple[int, str]]:
    """String constants (f-string parts included), docstrings excepted: what code could open a file by."""
    docstrings: set[int] = set()
    for node in nodes(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    for node in nodes(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            yield node.lineno, node.value


def check_config_readers(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in _walk(root):
        rel = _rel(root, path)
        if path.name in CONFIG_READERS and rel != f"config/{path.name}":
            found.append(Violation(rel, 0, "config-readers", f"a second copy of config/{path.name}"))
        if path.suffix != ".py" or rel.startswith("tests/"):
            continue
        tree, error = _parse(root, path)
        if error:
            found.append(error)
            continue
        assert tree is not None
        for number, value in _string_literals(tree):
            for name, owner in CONFIG_READERS.items():
                if name in value and rel != owner:
                    found.append(Violation(rel, number, "config-readers", f"names {name}: only {owner} reads it"))
    return found


# --------------------------------------------------------------------------------------------------------------
# Rules: forwarding headers, secrets from the environment, one secret reader (M1.2a; tests/lint/shell.py)


def check_forwarding_headers(root: Path) -> list[Violation]:
    from tests.lint.shell import check_forwarding_headers as check

    return check(root)


def check_secret_env(root: Path) -> list[Violation]:
    from tests.lint.shell import check_secret_env as check

    return check(root)


def check_secret_reader(root: Path) -> list[Violation]:
    from tests.lint.shell import check_secret_reader as check

    return check(root)


# --------------------------------------------------------------------------------------------------------------
# Rules: the one writer of policy_config, the blurb default (M1.3; tests/lint/policy.py)


def check_policy_writer(root: Path) -> list[Violation]:
    from tests.lint.policy import check_policy_writer as check

    return check(root)


def check_blurb_default(root: Path) -> list[Violation]:
    from tests.lint.policy import check_blurb_default as check

    return check(root)


# --------------------------------------------------------------------------------------------------------------
# Rules: the read lints of REQ-C1-08 and REQ-F2-16, the one mirror writer, the rank form (M1.4; tests/lint/reads.py)


def check_read_relations(root: Path) -> list[Violation]:
    from tests.lint.reads import check_read_relations as check

    return check(root)


def check_window_reader(root: Path) -> list[Violation]:
    from tests.lint.reads import check_window_reader as check

    return check(root)


def check_bounded_search(root: Path) -> list[Violation]:
    from tests.lint.reads import check_bounded_search as check

    return check(root)


def check_mirror_writer(root: Path) -> list[Violation]:
    from tests.lint.reads import check_mirror_writer as check

    return check(root)


def check_lexical_rank(root: Path) -> list[Violation]:
    from tests.lint.reads import check_lexical_rank as check

    return check(root)


def check_window_expiry(root: Path) -> list[Violation]:
    from tests.lint.reads import check_window_expiry as check

    return check(root)


def check_summary_validity(root: Path) -> list[Violation]:
    from tests.lint.reads import check_summary_validity as check

    return check(root)


def check_host_binding(root: Path) -> list[Violation]:
    from tests.lint.vendors import check_host_binding as check

    return check(root)


def check_prompt_rights(root: Path) -> list[Violation]:
    from tests.lint.llm import check_prompt_rights as check

    return check(root)


def check_evaluation_entry(root: Path) -> list[Violation]:
    from tests.lint.llm import check_evaluation_entry as check

    return check(root)


def check_prompt_builder(root: Path) -> list[Violation]:
    from tests.lint.llm import check_prompt_builder as check

    return check(root)


def check_system_prompt(root: Path) -> list[Violation]:
    from tests.lint.llm import check_system_prompt as check

    return check(root)


def check_cloud_credentials(root: Path) -> list[Violation]:
    from tests.lint.workflows import check_cloud_credentials as check

    return check(root)


# --------------------------------------------------------------------------------------------------------------
# Rule: the public-safety lint (OSS.1; tests/lint/public.py, standalone so CI also runs it before uv)


def check_merge_keys(root: Path) -> list[Violation]:
    from tests.lint.merge import scan

    return [Violation(f.path, f.line, "merge-keys", f.message) for f in scan(root)]


def check_public(root: Path) -> list[Violation]:
    from tests.lint.public import scan

    return [Violation(f.path, f.line, "public", f"{f.rule}: {f.message}") for f in scan(root)]


# --------------------------------------------------------------------------------------------------------------
# The rule table

RULES: tuple[Rule, ...] = (
    Rule("import-anthropic", "only es/llm imports anthropic", check_anthropic),
    Rule("import-eval-vendors", "openai only under eval/; Google's SDK nowhere", check_eval_vendors),
    Rule("import-ingest", "es/ingest imports neither warcio nor lxml", check_ingest),
    Rule("clock", "only es/clock.py reads the wall clock", check_clock),
    Rule("layout", "the tree of §11.3; the evaluation package is es_eval", check_layout),
    Rule("migration", "destructive statements carry contract-after; no transaction control", check_migration_files),
    Rule("config-readers", "one loader per config file; no second copy", check_config_readers),
    Rule("eval-text", "no article text, HTML or headline under eval/ outside authored queries", check_eval_text),
    Rule("eval-keys", "no judge or labeler key in workflows, Compose files or ops/infra/", check_eval_keys),
    Rule("forwarding-headers", "only es/shell/client_ip.py reads the client address", check_forwarding_headers),
    Rule("secret-env", "no secret-shaped name is read from the environment in es/", check_secret_env),
    Rule("secret-reader", "only es/config/secrets.py names the secret directory", check_secret_reader),
    Rule("policy-writer", "only the audited path, the seed and es-restore write policy_config", check_policy_writer),
    Rule("blurb-default", "the blurb switch ships off", check_blurb_default),
    Rule("read-relations", "read and prompt modules read only the four relations of §3.5.4", check_read_relations),
    Rule("window-reader", "search_window() alone reads window_days, as a scalar subquery", check_window_reader),
    Rule("bounded-search", "reads of the search tables carry listable and the window bound", check_bounded_search),
    Rule("mirror-writer", "sync_search_rows is the only writer of the mirrored columns", check_mirror_writer),
    Rule("lexical-rank", "no ts_rank_cd and no ranking on tsv", check_lexical_rank),
    Rule("window-expiry", "no migration fixes an expiry with a literal day-scale interval", check_window_expiry),
    Rule("summary-validity", "es/db/summaries.py alone reads the summary cache", check_summary_validity),
    Rule("host-binding", "only es/vendors/pinned.py binds an HTTP client to its hosts", check_host_binding),
    Rule("prompt-rights", "every Claude call names its prompt_rights; one caller of the SDK", check_prompt_rights),
    Rule("evaluation-entry", "only eval/ imports es.llm.evaluation", check_evaluation_entry),
    Rule("prompt-builder", "es/llm/builder.py alone reads text for a prompt, builds a request", check_prompt_builder),
    Rule("system-prompt", "the system prompt holds nothing volatile and is sent as read", check_system_prompt),
    Rule("cloud-credentials", "no workflow uses a cloud credential before M4c", check_cloud_credentials),
    Rule("merge-keys", "user state keyed by account_id; E-6 and E-7 in the graduation map (§8.13)", check_merge_keys),
    Rule("public", "no secret, personal path or address, private name or legal posture in the tree", check_public),
)  # fmt: skip


def run(root: Path, rules: Iterable[Rule] = RULES) -> list[Violation]:
    found: list[Violation] = []
    token = _TREES.set(_Trees())
    try:
        for rule in rules:
            found.extend(rule.check(root))
    finally:
        _TREES.reset(token)
    return sorted(set(found))
