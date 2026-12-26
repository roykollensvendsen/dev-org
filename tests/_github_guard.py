"""The suite's guard against a test running the real ``gh`` program (DEL-R38).

GitHub is one of the five live systems that DEL-R38 fixes tests never touch.
The suite already guards the operator's log, the loop's folders, the tmux
server and the machine helpers, but nothing stopped a test from running the
real ``gh`` program, which reads or changes the live board with the
operator's own login and only passes on a logged-in machine (GEN-R52).

This module holds the audit hook that ``conftest.py`` registers on
``subprocess.Popen``. When a test starts a program named ``gh`` the hook
resolves it and lets it run only when it lives inside the suite's own
temporary folder, a fake ``gh`` the test put there on its ``PATH``. A real
``gh`` (usually at ``/usr/bin/gh``) lives outside that folder, so a test that
reaches it fails at once with a message that names the command and tells the
author to fake it on the test's ``PATH`` instead.
"""

from __future__ import annotations

import os
import shutil
import tempfile

#: The program this guard polices: the GitHub CLI.
GH = "gh"

#: The suite's own temporary folder, fixed at import from the process temp
#: dir. A fake ``gh`` a test places there on its ``PATH`` is the test's own;
#: anything else named ``gh`` resolves outside it and is the real program.
TEST_TMP = os.path.realpath(tempfile.gettempdir())

#: The reason a real ``gh`` start is refused, naming the command and the cure.
REAL_GH_MESSAGE = (
    "a test may not run the real gh program; "
    "put a fake gh script on the test's PATH instead"
)


def is_in_test_tmp(path: str) -> bool:
    """Whether a resolved program lives inside the suite's own temporary folder."""
    return path == TEST_TMP or path.startswith(TEST_TMP + os.sep)


def is_gh_program(program: str) -> bool:
    """Whether this command would run the ``gh`` program."""
    return program.rsplit("/", 1)[-1] == GH


def resolved_path(program: str) -> str | None:
    """The absolute path this program would run, or None when it cannot be found."""
    if "/" in program:
        return os.path.realpath(program)
    found = shutil.which(program)
    return os.path.realpath(found) if found else None


def refuse_real_gh(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: refuse a test that starts a real ``gh`` program.

    ``subprocess.Popen`` fires this event in this process before any child
    starts, so the live board is never reached even when the caller would
    swallow an error. A program named ``gh`` whose resolved path is not a
    fake the test put in its own temporary folder would read or change the
    operator's live board, so it is refused on the spot.
    """
    if event != "subprocess.Popen":
        return
    argv = args[1] if len(args) > 1 else ()
    if not isinstance(argv, (list, tuple)):
        return
    program = str(argv[0]) if argv else ""
    if not is_gh_program(program):
        return
    where = resolved_path(program)
    if where is not None and is_in_test_tmp(where):
        return
    raise PermissionError(REAL_GH_MESSAGE)
