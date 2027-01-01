"""Put the shared-failure watch on the loop's event sink (issue #1893).

The watch (:mod:`dev_org.core.delivery.failures.shared_failure`) holds only the policy. This
seam gives it what the command owns: the board that files the main watch's
issues, and a lookup of the newest commit on main that changed a test's
file or the module the file names, read with git in the loop's checkout.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

from dev_org.core.delivery.failures.shared_failure import SharedFailureWatch
from dev_org.foundation.support.git_run import run_git

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.delivery.failures.shared_failure import SharedFailureBoard

    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]

#: The branch whose history names the commit that last changed a test's subject.
MAIN = "origin/main"


def subject_paths(test: str, root: pathlib.Path) -> list[str]:
    """The test's file and every source file named after the module it tests."""
    test_file = test.split("::", 1)[0]
    stem = pathlib.PurePosixPath(test_file).stem.removeprefix("test_")
    sources = sorted(str(path.relative_to(root)) for path in (root / "src").rglob(f"{stem}.py"))
    return [test_file, *sources]


def last_commit(root: pathlib.Path) -> Callable[[str], str]:
    """A lookup of the newest commit on main that changed a test's subject, as ``sha subject``."""

    def _lookup(test: str) -> str:
        args = ["log", "-1", "--format=%h %s", MAIN, "--", *subject_paths(test, root)]
        code, output = run_git(root, args)
        return output.strip() if code == 0 else ""

    return _lookup


def for_loop(on_event: Sink, board: Callable[[], SharedFailureBoard], root: pathlib.Path) -> Sink:
    """The loop's sink with the shared-failure watch counting each delivery's end."""
    return SharedFailureWatch(board, last_commit(root), on_event).sink(on_event)
