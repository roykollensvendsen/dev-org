"""The session report of writes to the operator's dev-org folders (DEL-R38).

DEL-R38 isolates tests from the operator's live state by path, not by kernel,
and names a mount sandbox as the next step only if a further leak is measured.
Nothing measured leaks until now, so this module is that measure: at the end of
a session ``conftest.py`` renders these records into a report that names every
file a test tried to create or change under the operator's two dev-org folders,
and the test that was running at the time — or says that none were. It changes
no isolation; the write audit hook in ``conftest.py`` still refuses a write and
fails the test that made it, exactly as it did before.

The report records what the audit hook sees, so it measures the path-based
guard itself: whether any test reached the operator's folders, and which. A
write that slips past the hook in a subprocess is added by the folder guard
in ``_live_folders_guard.py``, marked as found by comparing the folder.

The recorder is per process. The suite runs under pytest-xdist, so each worker
is its own process with its own records: every worker writes its report into
its own session temporary folder, and the controller prints its own summary.
Since every operator-folder write is refused and fails the test that made it,
a clean suite records nothing in any process, and the printed summary honestly
says none.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path as _Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: The report's file name inside the session's temporary folder.
REPORT_FILENAME = "operator-folder-writes.txt"

#: The heading that opens every report.
_HEADING = "The operator's dev-org folders"

#: The line a session with no writes ends on.
_NONE_LINE = "No file was created or changed in them while the session ran."


@dataclass(frozen=True)
class Record:
    """One write to an operator folder, and the test that was running.

    ``test`` is None when the write reached the operator's folder outside any
    test — during a fixture or between tests — which the report says plainly.
    """

    event: str
    path: str
    test: str | None
    outside: bool = False


#: How the report marks a change the folder guard found by comparing the folders.
_OUTSIDE_MARK = "found by comparing the folder, made outside this process"

#: The writes recorded this session, in the order they were seen.
_RECORDS: list[Record] = []

#: The test currently running, or None between tests.
_CURRENT_TEST: list[str | None] = [None]


def begin_session() -> None:
    """Clear the records for a fresh session."""
    _RECORDS.clear()
    _CURRENT_TEST[0] = None


#: The folder whose ``sitecustomize.py`` a Python child process imports at start.
CHILD_AUDIT_DIR = _Path(__file__).resolve().parent / "_child_audit"


def guard_children(folders: tuple[str, ...], suite_dir: str, suite_tmp: str) -> None:
    """Make every Python child process refuse a write to the operator's folders (issue #4872).

    The suite's working copy is always its own; its temporary folder is
    exempt only where it lies inside an operator folder, as in ``conftest.py``.
    """
    places = [suite_dir]
    if any(suite_tmp.startswith(folder + os.sep) for folder in folders):
        places.append(suite_tmp)
    os.environ["DEVORG_GUARDED_FOLDERS"] = os.pathsep.join(folders)
    os.environ["DEVORG_GUARDED_SUITE_PLACES"] = os.pathsep.join(places)
    paths = [str(CHILD_AUDIT_DIR), *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]
    os.environ["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(paths))
    own = sys.modules.get("sitecustomize")
    if own is not None and getattr(own, "__file__", "").startswith(str(CHILD_AUDIT_DIR)):
        own.ACTIVE[0] = False  # this process runs the conftest's own hook instead


def set_current_test(nodeid: str | None) -> None:
    """Name the test currently running, or None once it ends."""
    _CURRENT_TEST[0] = nodeid
    os.environ["DEVORG_GUARDED_TEST"] = nodeid or ""


def record(event: str, path: str) -> None:
    """Record one write to an operator folder under the current test."""
    _RECORDS.append(Record(event, path, _CURRENT_TEST[0]))


def record_outside(event: str, path: str, test: str | None) -> None:
    """Record a change the folder guard found, unless the audit hook named the path.

    The folder guard compares the folders around a test, so it also sees what a
    child process wrote. A path already recorded is not named twice.
    """
    if any(seen.path == path for seen in _RECORDS):
        return
    _RECORDS.append(Record(event, path, test, outside=True))


def records() -> list[Record]:
    """A copy of the writes recorded so far, for a test that drives the report."""
    return list(_RECORDS)


def render() -> str:
    """The report text, naming every write and its test, or saying none were."""
    lines = [_HEADING]
    if not _RECORDS:
        lines.append(_NONE_LINE)
        return "\n".join(lines)
    lines.append("These files were created or changed while the session ran:")
    lines += [_line(record) for record in _RECORDS]
    return "\n".join(lines)


def _line(record: Record) -> str:
    """One report line: the write, its path, its test, and how it was seen."""
    at = record.test if record.test is not None else "outside any test"
    line = f"  - {record.event}  {record.path}  (while {at} ran)"
    return f"{line}  [{_OUTSIDE_MARK}]" if record.outside else line


def report_file(folder: Path) -> Path:
    """The report's path inside a session's temporary folder."""
    return folder / REPORT_FILENAME
