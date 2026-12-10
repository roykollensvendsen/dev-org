#!/usr/bin/env python3
"""The light docs check: what a docs-only change must still pass, without pytest.

A markdown-only PR must not smuggle in a letter English never uses, and the few
tests that read documents (README, AGENTS.md, the spec, decisions, the deferred
list) must still see the change they depend on. Those are exactly the checks
the full suite runs in tests/test_english_only.py, tests/test_documentation.py
and tests/test_acceptance_references.py — all of them stdlib-only, with no
fixtures — plus the English rule over the changed commit messages
(scripts/english.py). This script runs those same functions under the plain
interpreter, so a docs-only PR gets the gate in well under a minute with no
`uv sync` and no pytest harness.

The functions are imported from the test modules by path and called directly; a
test that grows a fixture and so can no longer be called bare will fail loudly
here, which is the point — the docs gate must never silently lose a check.

    python scripts/check_docs.py origin/main..HEAD

Exit 1 names every failure; 0 means every doc check passed.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
#: The document-check test modules the light gate reuses, as paths from the root.
DOC_TEST_MODULES = (
    "tests/test_english_only.py",
    "tests/test_documentation.py",
    "tests/test_acceptance_references.py",
)


def load_module(path: pathlib.Path) -> object:
    """Import a Python file by path, outside any package, and return its module."""
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        msg = f"cannot import {path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    return module


def run_doc_tests() -> None:
    """Run every no-fixture ``test_*`` function in the document-check modules.

    Each failure is reported by module and test name. A test that needs a
    pytest fixture would be called with the wrong signature and raise here,
    which is a loud signal that the docs gate lost a check, not a silent skip.
    """
    failures = 0
    for rel in DOC_TEST_MODULES:
        module = load_module(ROOT / rel)
        for name in dir(module):
            if not name.startswith("test_"):
                continue
            func = getattr(module, name)
            if not callable(func):
                continue
            try:
                func()
            except Exception as exc:  # noqa: BLE001 - report every failure, keep going
                failures += 1
                print(f"{rel}::{name}: {exc}")  # noqa: T201
    if failures:
        msg = f"{failures} document check(s) failed"
        raise SystemExit(msg)


def check_english_on_range(commit_range: str) -> None:
    """Commit messages in the range stay English (the same rule the commits job runs)."""
    scripts = load_module(ROOT / "scripts" / "english.py")
    found = [line for _, message in scripts.messages(commit_range) for line in scripts.offence(message)]
    if found:
        msg = f"commit messages break the English rule: {found[:5]}"
        raise SystemExit(msg)


def main() -> None:
    """Run the document checks, then the English rule over the given range."""
    spring_range = sys.argv[1] if len(sys.argv) > 1 else "HEAD~1..HEAD"
    run_doc_tests()
    check_english_on_range(spring_range)
    print(f"Every document and message in {spring_range} is in English and well-formed.")  # noqa: T201


if __name__ == "__main__":
    main()
