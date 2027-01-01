"""Which copy of dev-org this program runs from: an installed one or a checkout.

DEL-R35 asks the loop to run an installed version, never a development
checkout, and the log is the only record of what dev-org did (LOG-R1). The
loop's ``loop.started`` record therefore names the copy it runs from, read
here: a copy whose package folder git tracks in a work tree is a ``checkout``,
any other is ``installed``. Only a checkout has a head commit; an installed
copy says ``None`` there, never a guess. Nothing here refuses a start.
"""

from __future__ import annotations

import pathlib

from dev_org.foundation.support.git_run import run_git

#: The folder of the running dev_org package, the copy this program runs from.
PACKAGE_DIR = pathlib.Path(__file__).resolve().parent.parent.parent.parent


def _git_line(folder: pathlib.Path, *args: str) -> str | None:
    """The first line git prints about ``folder``, or None when it answers nothing."""
    if not folder.is_dir():
        return None
    try:
        code, out = run_git(folder, args)
    except RuntimeError:  # no git, or git hung: nothing is known, so nothing is said
        return None
    lines = out.strip().splitlines()
    return lines[0] if code == 0 and lines else None


def install_facts(package_dir: pathlib.Path | None = None) -> dict[str, object]:
    """``install_kind``, ``install_path`` and ``install_commit`` of the running copy.

    A checkout names its git root and full head commit; an installed copy
    names its package folder and ``None`` for the commit.
    """
    folder = (package_dir or PACKAGE_DIR).resolve()
    root = _git_line(folder, "rev-parse", "--show-toplevel")
    # A copy installed into a checkout's own ignored .venv is still installed: git must track it.
    if root is None or _git_line(folder, "ls-files", "--", "__init__.py") is None:
        return {"install_kind": "installed", "install_path": str(folder), "install_commit": None}
    commit = _git_line(folder, "rev-parse", "HEAD")
    return {"install_kind": "checkout", "install_path": root, "install_commit": commit}
