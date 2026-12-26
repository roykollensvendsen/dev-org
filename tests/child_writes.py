"""Read what a test's Python children wrote into the operator's folders (DEL-R38).

``support/child_audit/sitecustomize.py`` runs in every Python child a test
starts and appends one line per refused write to a report file. This module
prepares the child's environment and turns that file into failures and
report records, so the write is named with its process and its test.
"""

from __future__ import annotations

import os
from pathlib import Path

import live_state_writes

#: The folder whose ``sitecustomize.py`` every Python child imports.
HOOK_DIR = Path(__file__).parent / "support" / "child_audit"

REPORT_ENV = "DEVORG_CHILD_AUDIT_REPORT"
FOLDERS_ENV = "DEVORG_CHILD_AUDIT_FOLDERS"
ALLOWED_ENV = "DEVORG_CHILD_AUDIT_ALLOWED"


def child_env(report: Path, folders: tuple[str, ...], allowed: tuple[str, ...] = ()) -> dict[str, str]:
    """The variables that make a test's Python children watch the folders.

    ``allowed`` names the suite's own folders inside them, such as a delivery's
    working copy and temporary folder, which a child may write.
    """
    paths = [str(HOOK_DIR), *filter(None, [os.environ.get("PYTHONPATH")])]
    return {
        "PYTHONPATH": os.pathsep.join(paths),
        REPORT_ENV: str(report),
        FOLDERS_ENV: os.pathsep.join(folders),
        ALLOWED_ENV: os.pathsep.join(allowed),
    }


def take(report: Path) -> list[str]:
    """Record each child write under the running test, and return their descriptions.

    The report file is removed once read, so none is left behind.
    """
    if not report.exists():
        return []
    lines = report.read_text(encoding="utf-8").splitlines()
    report.unlink()
    found = []
    for line in lines:
        event, path, command = ([*line.split("\t", 2), "", ""])[:3]
        live_state_writes.record(f"{event} by child `{command}`", path)
        found.append(f"{event} {path} by child `{command}`")
    return found
