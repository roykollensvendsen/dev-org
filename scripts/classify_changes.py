#!/usr/bin/env python3
"""Classify a pull request's changed files as a docs-only change or a code change.

A markdown-only PR (like a change to dev-org-specification.md) cannot break
Python code, so it must not pay for the full CI pipe (uv sync, ruff, mypy, the
900-test suite, the database). CI still has to gate it on the English rule and
the document-structure checks, but it does not need the heavy steps. The rule
below is the single source of truth for that decision: both the workflow's
`changes` job and the regression tests in tests/test_ci_change_classification.py
read it, so a path can never be classified one way in CI and another way in the
test that is supposed to hold CI honest.

A path is *docs* when it is a Markdown page anywhere, or lives under one of the
document trees (`skills/`, `docs/`, `decisions/`). Everything else is *code*,
including the workflow files themselves and this very script: a CI change must
be checked by CI, so `.github/workflows/*` and `scripts/*.py` can never skip the
heavy pipe. The classification is exclusive and exhaustive — docs XOR code —
because `code` is the fallback: every path either matches the finite docs set
or does not, so nothing falls through both and nothing falls through neither.

    python scripts/classify_changes.py origin/main..HEAD
    python scripts/classify_changes.py --paths a.md src/foo.py   # for tests

Exit 0 prints `docs` or `code`; the name alone is the answer the workflow reads.
"""

from __future__ import annotations

import argparse
import subprocess

#: The document trees. A Markdown page counts as docs wherever it lives, so a
#: spec page under spec/, a fixture README under suite/, or a root README all
#: count; the non-markdown fixtures beside them are code.
DOC_TREES = ("skills/", "docs/", "decisions/")


def is_docs(path: str) -> bool:
    """Whether a single changed path is documentation, not code."""
    return path.endswith(".md") or any(path.startswith(tree) for tree in DOC_TREES)


def kind_of(paths: list[str]) -> str:
    """The kind of the change: ``docs`` when every path is docs, else ``code``.

    One code path makes the whole change code: a docs PR that also touches a
    test is a code PR and pays for the full pipe. An empty list is treated as
    code — classify nothing as a docs-only change when nothing has been seen,
    because running everything is the safe default.
    """
    return "docs" if paths and all(is_docs(p) for p in paths) else "code"


def changed_paths(commit_range: str) -> list[str]:
    """The paths a range touched, in repository order."""
    result = subprocess.run(  # noqa: S603
        ["git", "diff", "--name-only", commit_range],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def main() -> int:
    """Classify a git range, or a paths list when ``--paths`` is given."""
    parser = argparse.ArgumentParser()
    parser.add_argument("range", nargs="?", help="commit range, e.g. origin/main..HEAD")
    parser.add_argument(
        "--paths",
        nargs="*",
        default=None,
        help="changed paths directly (for tests); overrides the range",
    )
    args = parser.parse_args()
    if args.paths is not None:
        paths = args.paths
    elif args.range:
        paths = changed_paths(args.range)
    else:
        paths = []
    print(kind_of(paths))  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
