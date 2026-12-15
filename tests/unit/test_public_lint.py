"""The public-safety lint (tests/lint/public.py; OSS.1 AC-7): one planted violation per rule is caught, the exclusions
and the allowlist hold, and the module stays a standalone, standard-library script.

Every planted string is joined from pieces, so this file does not carry what the lint looks for.
"""

from __future__ import annotations

import ast
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.lint import public
from tests.lint.harness import RULES
from tests.support.pins import REPO_ROOT

PUBLIC = REPO_ROOT / "tests" / "lint" / "public.py"
NAME = "e" + "xa"  # a hashed name token of the private input (brief K10)

# One line per rule, each from joined pieces.
SECRETS = {
    "anthropic": "key = " + "sk" + "-ant-" + "a1b2c3d4e5f6g7h8i9j0k1l2",
    "openai": "key = " + "sk" + "-proj-" + "A" * 24,
    "google": "key = " + "AI" + "za" + "B" * 35,
    "voyage": "key = " + "pa" + "-" + "x" * 32,
    "github classic": "token: " + "gh" + "p_" + "A" * 36,
    "github fine-grained": "token: " + "github" + "_pat_" + "A" * 30,
    "slack": "token: " + "xo" + "xb-" + "1" * 12,
    "aws": "id = " + "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "private key": "-----BEGIN RSA PRIVATE" + " KEY-----",
    "service key": "esk" + "_" + "a" * 40,
    "webhook secret": "whsec" + "_" + "a" * 24,
}
PRIVACY = {
    "email": "write to dev" + "@" + "corp.io",
    "user-dir": "see /" + "Users/someone/project",
    "home-path": "cat " + "~" + "/.env",
    "private-repo": "the technical" + "-" + "interview repository",
    "private-link": "https://claude" + ".ai/chat/1",
}
CURRENT = {
    "name-token": f"a small {NAME.capitalize()}-style service",
    "earlier-design": "restated from the pri" + "or design",
    "domain": "BASE = 'https://search.episteme" + ".live'",
}
LEGAL = {
    "the lawyer": "ask coun" + "sel first",
    "cap": "the operator's sig" + "ned cap",
    "cases": "two li" + "ve cases",
    "caption": "CNN v" + ". Perplex" + "ity",
    "caption 2": "Times v" + ". Open" + "AI",
    "caption 3": "Thomson Reuters v" + ". RO" + "SS",
}


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    return tmp_path


def _rules(tmp_path: Path, rel: str, line: str) -> list[str]:
    root = _tree(tmp_path, {rel: line})
    return [f.rule for f in public.scan(root, allowlist=tmp_path / "none.toml")]


@pytest.mark.parametrize("line", SECRETS.values(), ids=SECRETS.keys())
def test_each_secret_shape_is_caught(tmp_path: Path, line: str) -> None:
    assert _rules(tmp_path, "es/x.py", line) == ["secret"]


@pytest.mark.parametrize(("rule", "line"), PRIVACY.items(), ids=PRIVACY.keys())
def test_each_privacy_rule_is_caught(tmp_path: Path, rule: str, line: str) -> None:
    assert _rules(tmp_path, "docs/notes.md", line) == [rule]


@pytest.mark.parametrize(("rule", "line"), CURRENT.items(), ids=CURRENT.keys())
def test_each_current_content_rule_is_caught(tmp_path: Path, rule: str, line: str) -> None:
    assert _rules(tmp_path, "es/x.py", line) == [rule]


@pytest.mark.parametrize("line", LEGAL.values(), ids=LEGAL.keys())
def test_each_legal_posture_phrase_is_caught(tmp_path: Path, line: str) -> None:
    assert _rules(tmp_path, "docs/design/notes.md", line) == ["legal-posture"]


@pytest.mark.parametrize(
    "line",
    [
        "the " + NAME + " token alone",
        "the " + NAME + "-scale system",
        "the " + NAME.capitalize() + "Search client",
        "snake " + NAME + "_client",
    ],
)
def test_the_name_token_is_caught_alone_and_in_compounds(tmp_path: Path, line: str) -> None:
    assert _rules(tmp_path, "README.md", line) == ["name-token"]


@pytest.mark.parametrize("line", ["an example of " + NAME + "ct hexadecimal text", "e" + "xample.com"])
def test_a_word_that_merely_contains_the_token_is_not_a_hit(tmp_path: Path, line: str) -> None:
    assert _rules(tmp_path, "README.md", line) == []


@pytest.mark.parametrize(
    "line",
    [
        "scp out.json host:" + "~" + "/results/",  # a remote argument, not a local path
        "gcloud compute scp vm:" + "~" + "/run.out .",
        "a" + "~" + "/b is not at a token start",
    ],
)
def test_a_remote_or_mid_token_tilde_path_is_not_a_hit(tmp_path: Path, line: str) -> None:
    assert _rules(tmp_path, "eval/reports/vm.md", line) == []


@pytest.mark.parametrize(
    "address",
    [
        "1234+someone" + "@" + "users.noreply.github.com",
        "noreply" + "@" + "github.com",
        "es_owner" + "@" + "db.example.com",
        "a" + "@" + "example.org",
        "a" + "@" + "host.test",
        "a" + "@" + "mail.example",
        "a" + "@" + "nowhere.invalid",
    ],
)
def test_github_and_reserved_example_addresses_are_allowed(tmp_path: Path, address: str) -> None:
    assert _rules(tmp_path, "docs/x.md", f"contact {address}") == []


@pytest.mark.parametrize("record", ["docs/build/LEDGER.md", "docs/tickets/01_X.md", "docs/adr/ADR-001-x.md"])
def test_build_records_skip_the_current_content_rules_but_not_privacy_or_secrets(tmp_path: Path, record: str) -> None:
    current = [*CURRENT.values(), *LEGAL.values()]
    assert _rules(tmp_path, record, "\n".join(current)) == []
    found = _rules(tmp_path, record, "\n".join([SECRETS["anthropic"], PRIVACY["email"], PRIVACY["home-path"]]))
    assert sorted(found) == ["email", "home-path", "secret"]


@pytest.mark.parametrize(
    "rel",
    [
        "config/brand.toml",
        "docs/episteme-search-spec.md",
        "docs/spec_src/01_api.md",
        "docs/design/04_B1_api-contract.md",
        "docs/research/01_A1.md",
        "docs/research-ledger.md",
        "docs/brief.md",
        "docs/decomposition-prompt.md",
        "docs/OUTLINE_TRACE.md",
        "docs/overview/index.html",
        "docs/api/openapi-2026-12-03.json",
    ],
)
def test_the_domain_is_allowed_in_the_config_and_the_design_record(tmp_path: Path, rel: str) -> None:
    assert _rules(tmp_path, rel, CURRENT["domain"]) == []


@pytest.mark.parametrize(
    "rel", ["es/api/x.py", "eval/x.py", "ops/x.sh", "tests/x.py", "config/other.toml", ".github/x.yml", "README.md",
            "docs/README.md", "docs/api/notes.md"],
)  # fmt: skip
def test_the_domain_is_refused_in_the_shipping_tree(tmp_path: Path, rel: str) -> None:
    assert _rules(tmp_path, rel, CURRENT["domain"]) == ["domain"]


def test_an_allowlisted_line_passes_and_a_stale_entry_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"tests/fixture.py": "PLANTED = '" + SECRETS["anthropic"] + "'  # planted"})
    allow = tmp_path / "allow.toml"
    allow.write_text(
        '[[allow]]\npath = "tests/fixture.py"\nrule = "secret"\nline = "# planted$"\nreason = "a planted fixture"\n'
        '[[allow]]\npath = "tests/gone.py"\nrule = "email"\nline = "x"\nreason = "a line since removed"\n',
        encoding="utf-8",
    )
    found = public.scan(root, allowlist=allow)
    assert [(f.path, f.rule) for f in found] == [("tests/gone.py", "stale-allowlist")]


def test_an_allowlist_entry_matches_only_its_path_and_rule(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"a.py": SECRETS["anthropic"] + "  # planted", "b.py": SECRETS["anthropic"] + "  # planted"})
    allow = tmp_path / "allow.toml"
    allow.write_text('[[allow]]\npath = "a.py"\nrule = "secret"\nline = "planted"\nreason = "r"\n', encoding="utf-8")
    assert [(f.path, f.rule) for f in public.scan(root, allowlist=allow)] == [("b.py", "secret")]


@pytest.mark.parametrize(
    ("entry", "error"),
    [
        ('path = "a/*.py"\nrule = "secret"\nline = "x"\nreason = "r"', "one exact path"),
        ('path = "a.py"\nrule = "secret"\nline = "x"\nreason = " "', "one exact path and a reason"),
        ('path = "a.py"\nrule = "nope"\nline = "x"\nreason = "r"', "unknown rule"),
        ('path = "a.py"\nrule = "secret"\nreason = "r"', "lacks line"),
        ('path = "a.py"\nrule = "secret"\nline = ".*"\nreason = "r"', "matches any line"),
    ],
)
def test_a_malformed_allowlist_entry_is_refused(tmp_path: Path, entry: str, error: str) -> None:
    allow = tmp_path / "allow.toml"
    allow.write_text("[[allow]]\n" + entry + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        public.load_allowlist(allow)


def test_binary_and_gzip_files_are_skipped(tmp_path: Path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\0" + SECRETS["anthropic"].encode())
    (tmp_path / "data.json.gz").write_text(SECRETS["anthropic"], encoding="utf-8")
    assert public.scan(tmp_path, allowlist=tmp_path / "none.toml") == []


def test_a_git_root_scans_what_git_would_publish(tmp_path: Path) -> None:
    files = {"tracked.md": PRIVACY["email"], "untracked.md": PRIVACY["email"], "ignored/x.md": PRIVACY["email"]}
    _tree(tmp_path, {**files, ".gitignore": "ignored/"})
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t" + "@" + "example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "tracked.md"], check=True)
    found = [f.path for f in public.scan(tmp_path, allowlist=tmp_path / "none.toml")]
    assert found == ["tracked.md", "untracked.md"]  # never a file git ignores


@pytest.mark.parametrize(
    ("first", "second", "rule"),
    [
        ("restated from the pri" + "or", "design, as written", "earlier-design"),
        ("restated from the pri" + "or", "> spec" + "ification", "earlier-design"),
        ("ask the coun" + "sel's view and a", "| sig" + "ned", "legal-posture"),
        ("the operator's sig" + "ned", "  cap stands", "legal-posture"),
        ("two li" + "ve", "- cases", "legal-posture"),
        ("CNN v" + ".", "Perplex" + "ity", "legal-posture"),
    ],
)
def test_a_phrase_split_by_a_hard_wrap_is_caught_once(tmp_path: Path, first: str, second: str, rule: str) -> None:
    root = _tree(tmp_path, {"docs/notes.md": first + "\n" + second})
    found = public.scan(root, allowlist=tmp_path / "none.toml")
    assert [(f.line, f.rule) for f in found] == [(1, rule)]


def test_a_split_phrase_in_a_build_record_is_not_flagged(tmp_path: Path) -> None:
    assert _rules(tmp_path, "docs/build/LEDGER.md", "the pri" + "or\ndesign") == []


@pytest.mark.parametrize("words", ["designs", "spec" + "s", "spec" + "ification", "spec" + "ifications"])
def test_plural_and_long_forms_of_an_earlier_design_are_caught(tmp_path: Path, words: str) -> None:
    assert _rules(tmp_path, "docs/x.md", "the pri" + "or " + words) == ["earlier-design"]


def test_a_key_glued_to_an_identifier_by_an_underscore_is_caught(tmp_path: Path) -> None:
    assert _rules(tmp_path, "es/x.py", "TOKEN_" + SECRETS["anthropic"].split(" = ")[1]) == ["secret"]


def test_an_allowlist_entry_that_matches_two_lines_is_too_broad(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"a.py": "\n".join([SECRETS["anthropic"] + "  # planted"] * 2)})
    allow = tmp_path / "allow.toml"
    allow.write_text('[[allow]]\npath = "a.py"\nrule = "secret"\nline = "planted"\nreason = "r"\n', encoding="utf-8")
    assert [(f.path, f.rule) for f in public.scan(root, allowlist=allow)] == [("a.py", "broad-allowlist")]


def test_an_allowlist_entry_is_stale_once_its_line_changes(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"a.py": SECRETS["anthropic"] + "  # renamed"})
    allow = tmp_path / "allow.toml"
    allow.write_text('[[allow]]\npath = "a.py"\nrule = "secret"\nline = "planted"\nreason = "r"\n', encoding="utf-8")
    assert sorted(f.rule for f in public.scan(root, allowlist=allow)) == ["secret", "stale-allowlist"]


@pytest.mark.parametrize("script", ["tests/lint/public.py", "ops/ci/docs_only.py"])
def test_the_ci_scripts_parse_as_the_runner_s_python_3_12(script: str) -> None:
    """CI runs them with ubuntu-24.04's system Python before uv is set up (spec §11.6)."""
    ast.parse((REPO_ROOT / script).read_text(encoding="utf-8"), feature_version=(3, 12))


def test_the_name_hashes_equal_check_spec_s() -> None:
    tree = ast.parse((REPO_ROOT / "docs" / "spec_src" / "check_spec.py").read_text(encoding="utf-8"))
    assigned = next(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "TOKEN_HASHES" for t in node.targets)
    )
    assert isinstance(assigned, ast.Set)
    assert {ast.literal_eval(e) for e in assigned.elts} == public.TOKEN_HASHES


def test_the_module_imports_only_the_standard_library() -> None:
    tree = ast.parse(PUBLIC.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module is not None
            imported.add(node.module.split(".")[0])
    assert imported - {"__future__"} <= sys.stdlib_module_names, imported - sys.stdlib_module_names


def test_it_runs_as_a_script_in_isolated_mode(tmp_path: Path) -> None:
    _tree(tmp_path, {"README.md": "clean text"})
    script = [sys.executable, "-I", str(PUBLIC), "--root", str(tmp_path), "--allowlist", str(tmp_path / "none.toml")]
    clean = subprocess.run(script, capture_output=True, text=True, check=False, timeout=60)
    assert (clean.returncode, clean.stdout.strip()) == (0, "public: clean")
    _tree(tmp_path, {"README.md": PRIVACY["email"]})
    dirty = subprocess.run(script, capture_output=True, text=True, check=False, timeout=60)
    assert dirty.returncode == 1 and "README.md:1: [public:email]" in dirty.stdout


def test_make_lint_runs_it_as_the_public_rule(tmp_path: Path) -> None:
    rule = next(r for r in RULES if r.id == "public")
    _tree(tmp_path, {"es/x.py": CURRENT["domain"]})
    (violation,) = rule.check(tmp_path)
    assert (violation.path, violation.line, violation.rule) == ("es/x.py", 1, "public")
    assert violation.message.startswith("domain: ")


def test_ci_runs_it_before_the_scope_step_on_the_system_python() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["test"]["steps"]
    names = [s.get("run", "").strip() for s in steps]
    scope = next(i for i, s in enumerate(steps) if s.get("id") == "scope")
    lint = names.index("python3 tests/lint/public.py")
    assert lint < scope and "if" not in steps[lint]


# ---- only candidate lines are checked, with the same findings (ADR-050) ------------------------------------------

_SPLITS = [
    ("the pri" + "or", "design"), ("the pri" + "or private", "spec" + "ification"), ("a sig" + "ned", "cap"),
    ("two LI" + "VE", "cases"), ("CNN v" + ".", "Open" + "AI"), ("X V" + ".", "RO" + "SS"),
]  # fmt: skip
_SEPARATORS = ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
_PLANTS = [*SECRETS.values(), *PRIVACY.values(), *CURRENT.values(), *LEGAL.values()]


def _every_line(rel: str, text: str) -> list[public.Finding]:
    """The rules on every line, as ``scan`` ran them before it chose lines."""
    lines = text.splitlines()
    pairs = zip(lines, [*lines[1:], ""], strict=True)
    return sorted(
        {
            finding
            for number, (line, following) in enumerate(pairs, 1)
            for finding in [*public.check_line(rel, number, line), *public.check_break(rel, number, line, following)]
        }
    )


def _corpus() -> str:
    parts = [
        f"{before}{plant}{after}" for plant in _PLANTS for before, after in (("", ""), ("x ", " y"), ("\u00e9 ", "."))
    ]
    parts += [p.upper() for p in _PLANTS] + [p.replace(" ", "\t") for p in _PLANTS]
    # what ignoring case takes for an ASCII letter: long s, the dotted and dotless i, the Kelvin sign
    parts += [p.replace("s", "\u017f").replace("i", "\u0131") for p in _PLANTS]
    parts += [p.replace("i", "\u0130") for p in _PLANTS] + [
        f"{NAME}\u212a",
        f"\u212a {NAME}",
        f"{NAME}9{NAME.upper()}b",
    ]
    text = "\n".join(parts)
    for separator in _SEPARATORS:
        for lead in ["", " ", "\t", ">", "|", "*", "#", "-", "> - "]:
            text += "\nplain" + "".join(f"\n{a} {separator}{lead}{b}" for a, b in _SPLITS)
        text += separator + separator.join(_PLANTS) + separator
    return text


@pytest.mark.parametrize("rel", ["es/x.py", "docs/design/x.md", "docs/build/LEDGER.md"])
def test_the_scan_finds_what_checking_every_line_finds(tmp_path: Path, rel: str) -> None:
    text = _corpus()
    path = tmp_path / rel
    path.parent.mkdir(parents=True)
    path.write_bytes(text.encode())
    expected = _every_line(rel, text)
    planted = {"secret", "email", "user-dir", "home-path", "private-repo", "private-link"}
    if not rel.startswith("docs/build/"):
        planted |= {"name-token", "earlier-design", "legal-posture"} | ({"domain"} if rel.startswith("es/") else set())
    assert {f.rule for f in expected} == planted
    assert public.scan(tmp_path, allowlist=tmp_path / "none.toml") == expected


@pytest.mark.parametrize("plant", [*_PLANTS, *(f"{a}\n{b}" for a, b in _SPLITS)])
def test_each_plant_alone_gives_its_line_as_a_candidate(plant: str) -> None:
    """Alone, so that no other rule's literal on the line stands in for a missing one."""
    assert public.candidate_lines("es/x.py", plant, plant.splitlines()) == [1]


@pytest.mark.parametrize(
    "text",
    ["kiwi", "KIWI", "\u212aiwi", "theKiwiBird", "a9kiwi7", "x_kiwi\u00e9", "lot2049b", "B2049", "kiwis", "kiw\u0130"],
)
def test_the_distinct_tokens_of_a_text_are_those_of_its_lines(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setattr(public, "TOKEN_HASHES", {hashlib.sha256(t).hexdigest() for t in (b"kiwi", b"2049")})
    found = {t for t in public._tokens(text) if t in {"kiwi", "2049"}}
    assert public.named_tokens(text) == found
    assert bool(found) is bool(public.candidate_lines("README.md", text, [text]))


def test_a_lowered_text_keeps_its_length_and_every_letter_that_ignoring_case_matches() -> None:
    characters = [chr(c) for c in range(sys.maxunicode + 1) if not 0xD800 <= c <= 0xDFFF]
    assert all(len(public.lowered(c)) == 1 for c in characters)
    for letter in "abcdefghijklmnopqrstuvwxyz":
        matching = re.findall(f"(?i){letter}", "".join(characters))
        assert {public.lowered(c) for c in matching} == {letter}
