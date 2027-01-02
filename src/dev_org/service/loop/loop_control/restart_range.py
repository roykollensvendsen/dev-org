"""Whether the commits between two heads need the loop restarted (DEL-R58, issue #6787).

The one judgement every restarter asks: the loop's own code watch calls
``restart_need_between`` in its process, and the night watch runs this module
with the checkout and the two heads, so both read the same range the same way.
A range git cannot read restarts the loop, since a missed restart runs old code.
"""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING

from dev_org.foundation.support.git_run import run_git
from dev_org.service.loop.loop_control.restart_need import RESTART, RestartNeed, restart_need

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The words the night watch passes: the checkout, then the two heads.
_WORDS = ("CHECKOUT", "OLD", "NEW")


def _read(root: pathlib.Path, *words: str) -> str | None:
    """Git's output for ``words`` in ``root``, or None when git cannot answer."""
    try:
        code, out = run_git(root, words)
    except RuntimeError:
        return None
    return out if code == 0 else None


def restart_need_between(root: pathlib.Path, old: str, new: str) -> RestartNeed:
    """Whether the commits from ``old`` to ``new`` in ``root`` need the loop restarted."""
    paths = _read(root, "diff", "--name-only", old, new)
    bodies = _read(root, "log", "--format=%B%x00", f"{old}..{new}")
    if paths is None or bodies is None:
        return RestartNeed(RESTART, f"git cannot read the commits {old[:12]}..{new[:12]}")
    changed = [line.strip() for line in paths.splitlines() if line.strip()]
    return restart_need(changed, [body.strip() for body in bodies.split("\0") if body.strip()])


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m ... <checkout> <old> <new>``: write ``verdict<TAB>reason`` on one line."""
    words = list(sys.argv[1:] if argv is None else argv)
    if len(words) != len(_WORDS):
        sys.stderr.write(f"usage: restart_range {' '.join(_WORDS)}\n")
        return 2
    need = restart_need_between(pathlib.Path(words[0]), words[1], words[2])
    sys.stdout.write(f"{need.verdict}\t{need.reason}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
