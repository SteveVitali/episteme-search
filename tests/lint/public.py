#!/usr/bin/env python3
"""The public-safety lint (OSS.1): what a public repository's tracked files may not carry.

    python3 tests/lint/public.py [--root PATH] [--allowlist PATH]    exit 1 on any finding

Standard library only and free of ``tests.lint`` imports, so CI runs it on the runner's system Python before uv is
set up, on docs-only changes too (spec §11.6); ``make lint`` runs it as the harness rule ``public``. Like the
spec's ``check_spec.py`` it holds no literal of what it looks for: patterns are joined from pieces, and the name
tokens of the private input the brief's K10 keeps unnamed are compared by SHA-256 (the same set as
``check_spec.py``'s ``TOKEN_HASHES``; a unit test keeps the two equal).

It reads the files git would publish (tracked files and untracked files that are not ignored; outside a git
checkout, a walk that skips ``.git``, ``.venv`` and caches), skipping binary and ``*.gz`` files. A phrase rule also
reads each line joined to the next, so a phrase split by a hard wrap is caught. Its rules come in two classes:

* **Every tracked file, build records included** (privacy and secrets): ``secret`` (key and token shapes),
  ``email`` (an address whose domain is not GitHub's or reserved for examples), ``user-dir`` (the macOS user
  directory prefix), ``home-path`` (a home-relative path at the start of a token; a remote ``host:``-prefixed
  argument is not one), ``private-repo`` (a private repository's name) and ``private-link`` (private chat and
  document links).
* **Current content only** (the public face): ``name-token`` (a hashed name token, alone or in a compound),
  ``earlier-design`` (an earlier design or specification named as such, as words), ``legal-posture`` (the word for
  a lawyer, a cap signed in place of one, pending lawsuits named as such, a case caption against an AI vendor) and
  ``domain`` (the deployment's domain outside ``config/brand.toml``).

Exclusions. The current-content rules skip the append-only build records (``docs/build/``, ``docs/tickets/``,
``docs/adr/``): they quote the operator verbatim and are never rewritten (BM-HIST-01); the privacy and secret
rules still read them. The ``domain`` rule also skips the design and research record, where the domain documents
the configured deployment value that the spec reserves (Appendix D.2) and requirement rows name: the assembled
spec and its sources, ``docs/design/``, ``docs/research/``, the research ledger, the brief, the decomposition
prompt, the outline trace, ``docs/overview/`` and the generated ``docs/api/*.json``. The shipping tree (``es/``,
``eval/``, ``ops/``, ``tests/``, ``config/``, ``.github/``, the root files, ``docs/README.md``) has no such
exclusion.

Anything else is allowed only by a per-occurrence allowlist entry (``tests/lint/public_allowlist.toml``): a
path, a rule, a regular expression the line must match and a one-line reason; no globs. An entry that no longer
matches a finding is itself a finding (``stale-allowlist``), and so is one whose pattern matches more than one line
(``broad-allowlist``); a pattern that matches an empty line is refused.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

ALLOWLIST = Path("tests/lint/public_allowlist.toml")

# The same set as docs/spec_src/check_spec.py's TOKEN_HASHES (a unit test asserts equality).
TOKEN_HASHES = frozenset(
    {
        "4968d0cf3b24d26d1d37f6f9a34aa0aa8ce76a5ca80fe9b63d7e7ca51c884417",
        "736a5b48782eaae2065673cac7497fae468804d5c61d09a7b2c7521aed893a8f",
    }
)

# Pieces are joined so that this file does not contain what it looks for.
SECRET = re.compile(
    "|".join(
        [
            r"(?<![A-Za-z0-9])sk-(?:ant-|proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}",  # Anthropic, OpenAI
            "AI" + r"za[0-9A-Za-z_-]{30,}",  # Google
            r"\bpa" + r"-[A-Za-z0-9_-]{30,}",  # Voyage
            r"\bgh[opusr]" + r"_[A-Za-z0-9]{20,}",  # GitHub classic tokens
            r"\bgithub" + r"_pat_[A-Za-z0-9_]{22,}",  # GitHub fine-grained tokens
            r"\bxox[abposr]" + r"-[A-Za-z0-9-]{10,}",  # Slack
            "AK" + r"IA[0-9A-Z]{16}",  # AWS access key id
            "-----BEGIN [A-Z ]*PRIVATE" + " KEY",
            r"\besk" + r"_[0-9A-Za-z]{40,}",  # service keys (check_spec's "service key")
            r"\bwhsec" + r"_[0-9A-Za-z+/=]{20,}",
        ]
    )
)
EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+" + "@" + r"((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
EMAIL_DOMAINS = ("users.noreply." + "github.com", "github.com", "example.com", "example.net", "example.org")
EMAIL_TLDS = (".example", ".invalid", ".test")
USER_DIR = re.compile("/" + "Users/")
HOME_PATH = re.compile(r"(?<![\w:])" + "~" + "/")
PRIVATE_REPO = re.compile(r"(?i)\btechnical" + "-" + r"interview\b")
PRIVATE_LINK = re.compile(r"\bclaude\." + r"ai\b|\bdocs\.google" + r"\.com\b|\bdrive\.google" + r"\.com\b")
EARLIER_DESIGN = re.compile(r"(?i)\bprior\s+(?:private\s+)?(?:" + "designs?|" + "spec" + r"(?:ification)?s?)\b")
LEGAL_POSTURE = re.compile(
    "(?i)"
    + "|".join(
        [
            r"\bcoun" + r"sel\b",
            r"\bsigned\s+" + r"cap\b",
            r"\blive\s+" + r"cases?\b",
            r"\bv\.\s+(?:" + "Perplex" + "ity|" + "Open" + "AI|" + "RO" + r"SS)\b",
        ]
    )
)
DOMAIN = re.compile(r"(?i)\bepisteme\." + r"live\b")
WORD = re.compile(r"[a-z0-9]+")
CAMEL = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[0-9]+")

BUILD_RECORDS = ("docs/build/", "docs/tickets/", "docs/adr/")
DOMAIN_RECORD = (
    "config/brand.toml",
    "docs/episteme-search-spec.md",
    "docs/spec_src/",
    "docs/design/",
    "docs/research/",
    "docs/research-ledger.md",
    "docs/brief.md",
    "docs/decomposition-prompt.md",
    "docs/OUTLINE_TRACE.md",
    "docs/overview/",
)
DOMAIN_GENERATED = re.compile(r"docs/api/[^/]+\.json")
SKIP_DIRS = frozenset(
    {".git", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "node_modules"}
)

RULES = (
    "secret",
    "email",
    "user-dir",
    "home-path",
    "private-repo",
    "private-link",
    "name-token",
    "earlier-design",
    "legal-posture",
    "domain",
)


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [public:{self.rule}] {self.message}"


@dataclass(frozen=True)
class Allowed:
    path: str
    rule: str
    line: re.Pattern[str]
    reason: str


def tracked_files(root: Path) -> list[str]:
    """Repository-relative paths of the tracked files; a non-git root falls back to a walk."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        out = None
    if out is not None and (root / ".git").exists():
        return sorted(p for p in out.decode("utf-8", "surrogateescape").split("\0") if p)
    found = []
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in files:
            found.append(Path(directory, name).relative_to(root).as_posix())
    return sorted(found)


def read_text(path: Path) -> str | None:
    if path.suffix == ".gz" or not path.is_file():
        return None
    data = path.read_bytes()
    if b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _tokens(line: str) -> Iterator[str]:
    yield from WORD.findall(line.lower())
    for word in CAMEL.findall(line):
        yield word.lower()


def _names_token(line: str) -> bool:
    return any(hashlib.sha256(t.encode()).hexdigest() in TOKEN_HASHES for t in set(_tokens(line)))


def _email_allowed(domain: str) -> bool:
    domain = domain.lower()
    return any(domain == d or domain.endswith("." + d) for d in EMAIL_DOMAINS) or domain.endswith(EMAIL_TLDS)


def is_build_record(rel: str) -> bool:
    return rel.startswith(BUILD_RECORDS)


def domain_exempt(rel: str) -> bool:
    return rel.startswith(DOMAIN_RECORD) or bool(DOMAIN_GENERATED.fullmatch(rel))


# A phrase rule also reads a line joined to the next one (markup at the next line's start dropped), so a phrase that a
# hard wrap splits is still caught; only a match that crosses the break is reported there, on the first line.
_LEAD = re.compile(r"^[\s>|*#-]*")


def check_break(rel: str, number: int, line: str, following: str) -> Iterator[Finding]:
    """Findings of the phrase rules for a match that starts on ``line`` and ends on ``following``."""
    if is_build_record(rel):
        return
    joined = line.rstrip() + " " + _LEAD.sub("", following)
    cut = len(line.rstrip())
    for rule, pattern in (("earlier-design", EARLIER_DESIGN), ("legal-posture", LEGAL_POSTURE)):
        for m in pattern.finditer(joined):
            if m.start() < cut < m.end():
                yield Finding(rel, number, rule, f"a phrase split across lines ({m.group(0)!r})")


def check_line(rel: str, number: int, line: str) -> Iterator[Finding]:
    """Every finding of one line of one file."""
    if m := SECRET.search(line):
        yield Finding(rel, number, "secret", f"a key or token shape ({m.group(0)[:6]}…)")
    for m in EMAIL.finditer(line):
        if not _email_allowed(m.group(1)):
            yield Finding(rel, number, "email", f"an email address at {m.group(1)}")
    if USER_DIR.search(line):
        yield Finding(rel, number, "user-dir", "a local user-directory path")
    if HOME_PATH.search(line):
        yield Finding(rel, number, "home-path", "a home-relative local path")
    if PRIVATE_REPO.search(line):
        yield Finding(rel, number, "private-repo", "names a private repository")
    if PRIVATE_LINK.search(line):
        yield Finding(rel, number, "private-link", "a private chat or document link")
    if is_build_record(rel):
        return
    if _names_token(line):
        yield Finding(rel, number, "name-token", "names the private input (brief K10)")
    if EARLIER_DESIGN.search(line):
        yield Finding(rel, number, "earlier-design", "implies an earlier, larger design (brief K10)")
    if m := LEGAL_POSTURE.search(line):
        yield Finding(rel, number, "legal-posture", f"legal-review posture ({m.group(0)!r})")
    if DOMAIN.search(line) and not domain_exempt(rel):
        yield Finding(rel, number, "domain", "the deployment domain outside config/brand.toml")


def load_allowlist(path: Path) -> list[Allowed]:
    if not path.is_file():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = []
    for i, entry in enumerate(data.get("allow", [])):
        missing = {"path", "rule", "line", "reason"} - entry.keys()
        if missing:
            raise ValueError(f"{path}: allow[{i}] lacks {', '.join(sorted(missing))}")
        if entry["rule"] not in RULES:
            raise ValueError(f"{path}: allow[{i}] names an unknown rule {entry['rule']!r}")
        if any(ch in entry["path"] for ch in "*?[") or not entry["reason"].strip():
            raise ValueError(f"{path}: allow[{i}] needs one exact path and a reason")
        pattern = re.compile(entry["line"])
        if pattern.search("") is not None:
            raise ValueError(f"{path}: allow[{i}] has a line pattern that matches any line")
        entries.append(Allowed(entry["path"], entry["rule"], pattern, entry["reason"]))
    return entries


def scan(root: Path, allowlist: Path | None = None, files: Iterable[str] | None = None) -> list[Finding]:
    """Every finding under ``root`` not allowed by the allowlist, plus one per stale allowlist entry."""
    root = root.resolve()
    allowed = load_allowlist(allowlist if allowlist is not None else root / ALLOWLIST)
    used: dict[int, set[int]] = {}
    found: list[Finding] = []
    for rel in files if files is not None else tracked_files(root):
        text = read_text(root / rel)
        if text is None:
            continue
        lines = text.splitlines()
        for number, line in enumerate(lines, 1):
            following = lines[number] if number < len(lines) else ""
            for finding in [*check_line(rel, number, line), *check_break(rel, number, line, following)]:
                hits = [
                    i for i, a in enumerate(allowed) if a.path == rel and a.rule == finding.rule and a.line.search(line)
                ]
                if hits:
                    for i in hits:
                        used.setdefault(i, set()).add(number)
                else:
                    found.append(finding)
    for i, a in enumerate(allowed):
        if i not in used:
            found.append(Finding(a.path, 0, "stale-allowlist", f"allowlist entry for {a.rule} matches no finding"))
        elif len(used[i]) > 1:
            where = ", ".join(str(n) for n in sorted(used[i]))
            found.append(Finding(a.path, 0, "broad-allowlist", f"allowlist entry for {a.rule} matches lines {where}"))
    return sorted(set(found))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tests/lint/public.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--allowlist", type=Path, default=None)
    args = parser.parse_args(argv)
    findings = scan(args.root, args.allowlist)
    for finding in findings:
        print(finding)
    if findings:
        print(f"public: {len(findings)} finding(s)", file=sys.stderr)
        return 1
    print("public: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
