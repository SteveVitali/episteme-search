#!/usr/bin/env python3
"""Decide whether a change is docs-only, so the `test` job skips its work and reports success (spec §11.6).

"Docs" is ``docs/`` without ``docs/api/``, ``docs/site/``, ``docs/design/schema/``, ``docs/design/capacity/`` and
``docs/research/data/``, whose files are inputs of the build. Anything else, an empty change list, or a diff that
cannot be computed means "not docs-only": the job runs. The public-safety lint (``tests/lint/public.py``) is not
skipped: it runs before this classification, on every change (§11.6; OSS.1).

    python3 ops/ci/docs_only.py --base <sha> --head <sha>    prints docs_only=true|false (GITHUB_OUTPUT format)

Standard library only; runs on the runner's system Python before uv is set up.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Iterable

DOCS_PREFIX = "docs/"
BUILD_INPUTS = (
    "docs/api/",
    "docs/site/",
    "docs/design/schema/",
    "docs/design/capacity/",
    "docs/research/data/",
)
_NO_COMMIT = "0" * 40


def is_docs_path(path: str) -> bool:
    return path.startswith(DOCS_PREFIX) and not path.startswith(BUILD_INPUTS)


def is_docs_only(paths: Iterable[str]) -> bool:
    changed = [p.strip() for p in paths if p.strip()]
    return bool(changed) and all(is_docs_path(p) for p in changed)


def changed_paths(base: str, head: str) -> list[str] | None:
    """Paths changed between ``base`` and ``head`` (three-dot: since their merge base); None if unknowable."""
    if not base or not head or base == _NO_COMMIT:
        return None
    proc = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"{base}...{head}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        print(f"docs_only: git diff failed: {proc.stderr.strip()}", file=sys.stderr)
        return None
    return proc.stdout.splitlines()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    args = parser.parse_args(argv)
    paths = changed_paths(args.base, args.head)
    docs_only = paths is not None and is_docs_only(paths)
    line = f"docs_only={'true' if docs_only else 'false'}"
    print(line)
    print(f"docs_only: {len(paths) if paths is not None else 'unknown'} changed path(s)", file=sys.stderr)
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
