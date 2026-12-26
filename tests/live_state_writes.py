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
write that slips past the hook in a subprocess is not this process's record;
the suite's snapshot guards in ``conftest.py`` still catch such a change.

The recorder is per process. The suite runs under pytest-xdist, so each worker
is its own process with its own records: every worker writes its report into
its own session temporary folder, and the controller prints its own summary.
Since every operator-folder write is refused and fails the test that made it,
a clean suite records nothing in any process, and the printed summary honestly
says none.
"""

from __future__ import annotations

from dataclasses import dataclass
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


#: The writes recorded this session, in the order they were seen.
_RECORDS: list[Record] = []

#: The test currently running, or None between tests.
_CURRENT_TEST: list[str | None] = [None]


def begin_session() -> None:
    """Clear the records for a fresh session."""
    _RECORDS.clear()
    _CURRENT_TEST[0] = None


def set_current_test(nodeid: str | None) -> None:
    """Name the test currently running, or None once it ends."""
    _CURRENT_TEST[0] = nodeid


def record(event: str, path: str) -> None:
    """Record one write to an operator folder under the current test."""
    _RECORDS.append(Record(event, path, _CURRENT_TEST[0]))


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
    for record in _RECORDS:
        at = record.test if record.test is not None else "outside any test"
        lines.append(f"  - {record.event}  {record.path}  (while {at} ran)")
    return "\n".join(lines)


def report_file(folder: Path) -> Path:
    """The report's path inside a session's temporary folder."""
    return folder / REPORT_FILENAME
