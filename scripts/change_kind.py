#!/usr/bin/env python3
"""Say whether a pull request changes only text, and which pages it changed (GEN-R51).

A change that touches only text, such as Markdown, skills or decision records,
runs only the text checks, and they finish within a minute (issue #5901). The
workflow's `changes` job pipes the changed files here, with the event name as
the one argument; this script prints two of the job's outputs:

- `text`: `true` on a pull request where no file can affect running code.
  What counts as code is the shared rule's list in
  `src/dev_org/core/module_tests.py`, so the workflow itself is code and a CI
  change is always checked by the full CI. A push to main is never text-only.
- `pages`: on a text-only pull request whose files are all Markdown, those
  pages, space-separated. The documented commands of an unchanged page run
  unchanged code against an unchanged page, as they did on main, so only the
  changed pages' commands run. Empty means every page's commands run.

This job installs nothing, so the rule is loaded by its path.
"""

from __future__ import annotations

import importlib.util
import sys
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULE = ROOT / "src" / "dev_org" / "core" / "module_tests.py"


def _code_patterns() -> tuple[str, ...]:
    """The shared rule's patterns for what can affect running code."""
    spec = importlib.util.spec_from_file_location("module_tests", RULE)
    if spec is None or spec.loader is None:
        message = f"cannot load {RULE}"
        raise ImportError(message)
    rule = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = rule  # a dataclass looks its module up by name
    spec.loader.exec_module(rule)
    patterns: tuple[str, ...] = rule.CODE_PATTERNS
    return patterns


CODE_PATTERNS = _code_patterns()


def is_text_only(paths: list[str]) -> bool:
    """Whether none of ``paths`` can change running code or the workflow."""
    return bool(paths) and not any(fnmatch(path, pattern) for path in paths for pattern in CODE_PATTERNS)


def kind(paths: list[str], event: str) -> dict[str, str]:
    """The `text` and `pages` outputs for these changed paths and this event."""
    text = event == "pull_request" and is_text_only(paths)
    markdown = text and all(path.endswith(".md") for path in paths)
    return {"text": str(text).lower(), "pages": " ".join(sorted(paths)) if markdown else ""}


def main(argv: list[str]) -> int:
    """Read changed paths from standard input and print the outputs."""
    event = argv[1] if len(argv) > 1 else ""
    paths = [line.strip() for line in sys.stdin if line.strip()]
    for name, value in kind(paths, event).items():
        sys.stdout.write(f"{name}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
