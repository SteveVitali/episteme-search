"""``python -m tests.lint [--root PATH] [--rule ID ...]``: run the lint harness; exit 1 on any violation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tests.lint.harness import RULES, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.lint", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--rule", action="append", choices=[r.id for r in RULES], help="run only these rules")
    args = parser.parse_args(argv)
    rules = [r for r in RULES if not args.rule or r.id in args.rule]
    violations = run(args.root.resolve(), rules)
    for violation in violations:
        print(violation)
    names = ", ".join(r.id for r in rules)
    if violations:
        print(f"lint: {len(violations)} violation(s) [{names}]", file=sys.stderr)
        return 1
    print(f"lint: clean [{names}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
