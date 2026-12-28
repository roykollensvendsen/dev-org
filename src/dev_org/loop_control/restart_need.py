"""Whether the merged changes since the loop started need a restart (DEL-R58, issue #5394).

The running loop holds the program it started with. A change to the program's
source, its dependencies or a script the loop calls only takes effect after a
restart; a change to only the specification, documentation, tests or CI does
not. A pull request can also ask for a restart with a line ``Restart: yes`` in
its body, which reaches main as the merge commit's body.

The caller reads the changed paths and the commit bodies from git and hands
them in; this module only decides. A path it cannot place asks for a restart,
since a restart costs a wait and a missed one runs old code.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

RESTART = "restart"
KEEP_RUNNING = "keep running"

# The files that change what the running program is.
_PROGRAM_FILES = ("pyproject.toml", "uv.lock")
_PROGRAM_FOLDERS = ("src/", "scripts/")

# The folders whose change leaves the running program as it is, by the name
# the reason gives them. A Markdown file outside the program's folders counts
# as documentation.
_STILL_FOLDERS = (("spec/", "spec/"), ("docs/", "docs/"), ("tests/", "tests/"), (".github/", "CI"))
_DOCS = "docs/"

_ASKS_RESTART = re.compile(r"^\s*restart\s*:\s*(yes|true|1)\s*$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class RestartNeed:
    """The answer: ``restart`` or ``keep running``, and why in one line."""

    verdict: str
    reason: str

    @property
    def restart(self) -> bool:
        """Whether the loop should restart."""
        return self.verdict == RESTART


def restart_need(paths: Iterable[str], bodies: Iterable[str]) -> RestartNeed:
    """Sort the changes since the loop started into needing a restart or not.

    ``paths`` are the repository paths the commits touched, ``bodies`` their
    commit message bodies.
    """
    for body in bodies:
        if _ASKS_RESTART.search(body):
            return RestartNeed(RESTART, "a merged change asks for a restart in its body")
    kinds: list[str] = []
    for path in paths:
        kind = _still_kind(path)
        if kind is None:
            return RestartNeed(RESTART, _restart_reason(path))
        if kind not in kinds:
            kinds.append(kind)
    if not kinds:
        return RestartNeed(KEEP_RUNNING, "no commits since the loop started")
    return RestartNeed(KEEP_RUNNING, f"only {_joined(kinds)} changed")


def _still_kind(path: str) -> str | None:
    """The kind of a path that leaves the loop running, or None when it needs a restart."""
    if _is_program(path):
        return None
    for folder, kind in _STILL_FOLDERS:
        if path.startswith(folder):
            return kind
    return _DOCS if path.endswith(".md") else None


def _is_program(path: str) -> bool:
    return path in _PROGRAM_FILES or path.startswith(_PROGRAM_FOLDERS)


def _restart_reason(path: str) -> str:
    if _is_program(path):
        return f"{path} changed, which the running loop uses"
    return f"{path} changed, and dev-org cannot tell whether the loop uses it"


def _joined(kinds: list[str]) -> str:
    ordered = sorted(kinds, key=_order)
    if len(ordered) == 1:
        return ordered[0]
    return ", ".join(ordered[:-1]) + " and " + ordered[-1]


def _order(kind: str) -> int:
    names = [name for _, name in _STILL_FOLDERS]
    return names.index(kind)


#: The line that parts the changed paths from the commit bodies on the input.
SEPARATOR = "--"


def judge_text(text: str) -> str:
    """The answer for the watch's input, as ``verdict<TAB>reason``.

    The night watch pipes in the changed paths, one per line, then a line
    ``--``, then the commit bodies of the same range; this is that rule's
    one-line answer, which the watch logs as it is.
    """
    lines = text.splitlines()
    cut = lines.index(SEPARATOR) if SEPARATOR in lines else len(lines)
    paths = [line.strip() for line in lines[:cut] if line.strip()]
    bodies = ["\n".join(lines[cut + 1 :])]
    need = restart_need(paths, bodies)
    return f"{need.verdict}\t{need.reason}"


def main() -> int:
    """Read the watch's input on standard input and write the answer line."""
    sys.stdout.write(judge_text(sys.stdin.read()) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
