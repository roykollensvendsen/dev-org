#!/usr/bin/env python3
"""Sort the files a change touched into what CI must run for it (ADR-DEV-036).

CI runs what a change touched. The workflow's `changes` job lists the changed
files and pipes them here, with the event name as the one argument; this
script prints the job's outputs, one `name=value` line each:

- `code`: something outside the terminal view's leaf module can affect running
  code, so the full groups run. A change to the workflow itself counts, so a CI
  change is always checked by the full CI.
- `docs`: some file is neither code nor test.
- `tui`: on a pull request, the only code touched lies under the terminal
  view's folder. No other module imports that folder (issue #1028), so its own
  tests, its lint and types, and the documentation tests cover what it can
  break; the full groups are skipped.

A push to main never takes the narrow path: it keeps `code` true for any code
change, so the full groups run after every merge and a miss shows as a red main.
"""

from __future__ import annotations

import sys
from fnmatch import fnmatch
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: Files that can affect running code; a change to any of them is "code".
CODE_PATTERNS = ("src/*", "tests/*", "pyproject.toml", "uv.lock", ".github/workflows/*", "scripts/*.py")
#: The leaf module whose own tests cover a change made only inside it.
TUI_FOLDER = "src/dev_org/tui/"


def classify(paths: Iterable[str], event: str) -> dict[str, bool]:
    """What a change of these files on this event needs CI to run."""
    code = docs = tui = False
    for path in paths:
        if not path:
            continue
        if path.startswith(TUI_FOLDER):
            tui = True
        elif any(fnmatch(path, pattern) for pattern in CODE_PATTERNS):
            code = True
        else:
            docs = True
    if tui and (code or event != "pull_request"):
        # Code outside the view, or a push to main: the full groups run.
        code, tui = True, False
    return {"code": code, "docs": docs, "tui": tui}


def main(argv: list[str]) -> int:
    """Read changed paths from standard input and print the job's outputs."""
    event = argv[1] if len(argv) > 1 else ""
    result = classify((line.strip() for line in sys.stdin), event)
    for name, value in result.items():
        sys.stdout.write(f"{name}={'true' if value else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
