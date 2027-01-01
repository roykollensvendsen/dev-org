#!/usr/bin/env python3
"""Check a change against the contracts between modules (issue #1463, MOD-R3, MOD-R4).

Usage: ``git diff --name-only BASE... | python scripts/contract_check.py BASE_TREE [--tests-out FILE]
[--note-out FILE]``

Reads the changed paths from standard input, and every ``module.toml`` in
``BASE_TREE`` (a checkout of the base) and in this checkout. It refuses a
contract file changed without a raised version, or a raised major a consumer
still names; it writes the consumers' contract tests to run, and the pull
request's contract-change section when a contract file changed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dev_org.core.plan.modules.contracts import (
    Declared,
    consumer_tests,
    contract_change,
    declared,
    read_contract_tests,
    version_problems,
)

ROOT = Path(__file__).resolve().parent.parent


def modules_in(root: Path) -> list[Declared]:
    """Every module declared under a checkout's ``src``, with folders relative to the checkout."""
    return [
        declared(str(path.parent.relative_to(root)), path.read_text())
        for path in sorted((root / "src").rglob("module.toml"))
    ]


def main(argv: list[str], changed: list[str]) -> int:
    """Refuse a broken contract change; write the tests to run and the pull request's note."""
    parser = argparse.ArgumentParser()
    parser.add_argument("base_tree", type=Path)
    parser.add_argument("--tests-out", type=Path)
    parser.add_argument("--note-out", type=Path)
    args = parser.parse_args(argv)
    before, after = modules_in(args.base_tree), modules_in(ROOT)
    tests = read_contract_tests(ROOT)
    selected = consumer_tests(changed, after, tests)
    note = contract_change(changed, after, tests)
    if args.tests_out:
        args.tests_out.write_text("".join(f"{path}\n" for path in selected))
    if args.note_out:
        args.note_out.write_text("\n".join(note) + "\n" if note else "")
    out = [f"contract tests to run: {len(selected)}", *(note or ["no contract file changed"])]
    out += [f"::error::{problem}" for problem in version_problems(changed, before, after)]
    sys.stdout.write("\n".join(out) + "\n")
    return 1 if any(line.startswith("::error::") for line in out) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], [line.strip() for line in sys.stdin if line.strip()]))
