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
in ``_live_folders_guard.py``, marked as found by comparing the folder. The
report always counts these on a line of its own, ``snapshot only: <n>
changes``, so the need for a mount sandbox rests on a number (issue #4922),
and counts apart those still left with more than one suspect (issue #5127).
The whole session report ends on ``unexplained writes: <n>``, the changes no
one writer was named for, and the session's JUnit file carries the same count
(issue #5281).

The recorder is per process. The suite runs under pytest-xdist, so each worker
is its own process with its own records: every worker writes its report into
its own session temporary folder, and the controller prints its own summary.
Since every operator-folder write is refused and fails the test that made it,
a clean suite records nothing in any process, and the printed summary honestly
says none.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: The report's file name inside the session's temporary folder.
REPORT_FILENAME = "operator-folder-writes.txt"

#: What opens the line naming the day the session ran.
DATE_LINE = "session date: "

#: What opens the report's closing line, the count a program reads from a CI log (issue #5044).
TOTAL_LINE = "live-folder snapshot-only changes: "

#: What opens the line counting changes no writer could be named for (issue #5127).
UNPINNED_LINE = "snapshot-only changes left with more than one suspect: "

#: What opens the session report's last line: changes the snapshot saw with no one writer named (issue #5281).
UNEXPLAINED_LINE = "unexplained writes: "

#: The JUnit property of the session that carries the same count, so CI runs add up without the log.
UNEXPLAINED_PROPERTY = "unexplained_writes"

#: The key a parallel worker hands its reads of the operator's folders on under (DEL-R62).
READS_PROPERTY = "operator_folder_reads"

#: The heading that opens every report.
_HEADING = "The operator's dev-org folders"

#: The command that reruns each suspect alone to find the writer (issue #5053).
RERUN_COMMAND = "uv run python scripts/rerun_suspects.py"

#: The command that runs one suspect alone, in one process, so the folder guard sees only it (issue #5202).
ALONE_COMMAND = "uv run pytest -n 0 -p no:randomly"

#: The line above those commands, saying how to read their results.
ALONE_HEADING = "      run each suspect alone; the writer's run fails on the change:"

#: The widest a rerun line may be, in columns.
_WIDTH = 80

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
    child: bool = False
    candidates: tuple[str, ...] = ()
    suspects: tuple[str, ...] = ()
    command: str = ""
    starters: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    writer: str = ""
    unnamed_why: str = ""
    known_writer: bool = False
    real_home: tuple[str, ...] = ()
    found_by_rerun: bool = False


#: What a change found by comparing the folders says when no child of a test was alive.
_NO_SUSPECT = "no suspect found"

#: How the report marks a change the folder guard found by comparing the folders.
_OUTSIDE_MARK = "caught by the folder snapshot: found by comparing the folder, made outside this process"

#: How the report marks a write the guard in a Python child refused.
_CHILD_MARK = "refused in a child process"

#: The writes recorded this session, in the order they were seen.
_RECORDS: list[Record] = []

#: The test currently running, or None between tests.
_CURRENT_TEST: list[str | None] = [None]

#: The unexplained writes each finished parallel worker counted, added up on the controller.
_WORKER_UNEXPLAINED: list[int] = []

#: The files a test read in the operator's folders, as ``(test, path)``, in the order seen (DEL-R62).
_READS: list[tuple[str, str]] = []

#: What opens the session report's line counting those reads.
READS_LINE = "reads of the operator's dev-org folders: "


def begin_session() -> None:
    """Clear the records for a fresh session."""
    _RECORDS.clear()
    _WORKER_UNEXPLAINED.clear()
    _READS.clear()
    _CURRENT_TEST[0] = None


def record_reads(test: str, paths: list[str]) -> None:
    """Record the files one test read in the operator's folders, for the session report (DEL-R62)."""
    _READS.extend((test, path) for path in paths)


def reads() -> list[list[str]]:
    """The recorded reads as ``[test, path]`` pairs, plain enough to pass from a worker to its controller."""
    return [[test, path] for test, path in _READS]


def add_worker_reads(pairs: list[list[str]]) -> None:
    """Add the reads one finished parallel worker recorded to this process's report."""
    _READS.extend((test, path) for test, path in pairs)


def read_lines() -> list[str]:
    """The count of reads of the operator's folders, always present, then each read and its test."""
    return [f"{READS_LINE}{len(_READS)}", *(f"  - read  {path}  (by {test})" for test, path in _READS)]


def add_worker_unexplained(count: int) -> None:
    """Add the unexplained writes one parallel worker counted to this process's total."""
    _WORKER_UNEXPLAINED.append(count)


def unexplained() -> list[Record]:
    """The snapshot-only changes no one writer was named for (issue #5281).

    A change put down to exactly one test, by its git run, its shell run or one
    child's lifetime, is explained; every other change the snapshot saw is not.
    """
    return [record for record in snapshot_only() if not record.writer]


def unexplained_count() -> int:
    """The unexplained writes of this process and of every parallel worker that reported to it."""
    return len(unexplained()) + sum(_WORKER_UNEXPLAINED)


def session_report(kept: str, day: date | None = None) -> str:
    """The whole session report: the folder report, its reads, the kept count, and the unexplained writes last."""
    return "\n".join([render(day), *read_lines(), kept, f"{UNEXPLAINED_LINE}{unexplained_count()}"])


def set_current_test(nodeid: str | None) -> None:
    """Name the test currently running, or None once it ends."""
    _CURRENT_TEST[0] = nodeid


def record(event: str, path: str) -> None:
    """Record one write to an operator folder under the current test."""
    _RECORDS.append(Record(event, path, _CURRENT_TEST[0]))


def record_outside(
    event: str, path: str, test: str | None, candidates: tuple[str, ...] = (), suspects: tuple[str, ...] = ()
) -> None:
    """Record a change the folder guard found, unless the audit hook named the path.

    The folder guard compares the folders around a test, so it also sees what a
    child process wrote. A path already recorded is not named twice. The
    ``candidates`` are every test running on any worker meanwhile (issue #4905),
    and the ``suspects`` every test whose child was alive when it was found (issue #4914).
    """
    if any(seen.path == path for seen in _RECORDS):
        return
    _RECORDS.append(
        Record(event, path, test, outside=True, candidates=tuple(candidates), suspects=tuple(suspects))
    )


def name_starters(paths: list[str], starters: tuple[str, ...]) -> None:
    """Add the tests that started a non-Python child to the snapshot-only changes at ``paths``.

    Each starter reads ``<test> (<program>)``; the child may have exited before
    the snapshot, so it is named by its start, not by being alive (issue #4990).
    """
    if starters:
        _add_to_snapshot_only(paths, starters=tuple(starters))


def name_commands(paths: list[str], commands: tuple[str, ...]) -> None:
    """Add the commands the tests started to the snapshot-only changes at ``paths`` (issue #5005).

    Each command reads ``<test>: <first three words>``; the report lists them
    under the change, so a suspect test becomes a suspect command.
    """
    if commands:
        _add_to_snapshot_only(paths, commands=tuple(commands))


def name_real_home(paths: list[str], tests: tuple[str, ...]) -> None:
    """Mark the tests whose non-Python child ran with the operator's real ``HOME`` (issue #5154)."""
    if tests:
        _add_to_snapshot_only(paths, real_home=tuple(tests))


def name_writer(path: str, writer: str, why: str) -> None:
    """Name the one test whose child wrote ``path``, or why it could not be named (issue #5061)."""
    for index, seen in enumerate(_RECORDS):
        if seen.outside and seen.path == path:
            _RECORDS[index] = replace(seen, writer=writer, unnamed_why=why)


def name_rerun(path: str, writers: list[str]) -> None:
    """Put the end-of-session rerun's answer on the change at ``path`` (issue #5211).

    One writer pins the change; none, or several, keeps the suspects and says so.
    """
    for index, seen in enumerate(_RECORDS):
        if seen.outside and seen.path == path:
            _RECORDS[index] = _after_rerun(seen, writers)


def _after_rerun(seen: Record, writers: list[str]) -> Record:
    """``seen`` with the rerun's one writer, or with why the rerun did not narrow it."""
    if len(writers) == 1:
        return replace(seen, writer=writers[0], found_by_rerun=True)
    answer = f"rerun found writers: {', '.join(writers)}" if writers else "rerun found no writer"
    return replace(seen, unnamed_why="; ".join(filter(None, [seen.unnamed_why, answer])))


def name_known_writer(path: str, writer: str) -> None:
    """Name the test whose logged ``git`` or shell run held ``path`` as its known writer (issue #5167)."""
    for index, seen in enumerate(_RECORDS):
        if seen.outside and seen.path == path:
            _RECORDS[index] = replace(seen, writer=writer, unnamed_why="", known_writer=True)


def _add_to_snapshot_only(paths: list[str], **fields: tuple[str, ...]) -> None:
    """Set ``fields`` on each snapshot-only change at ``paths`` that has none of them yet."""
    wanted = set(paths)
    for index, seen in enumerate(_RECORDS):
        unset = not any(getattr(seen, name) for name in fields)
        if seen.outside and seen.path in wanted and unset:
            _RECORDS[index] = replace(seen, **fields)  # type: ignore[arg-type]


def child_records(log: Path, start: int = 0) -> list[Record]:
    """The writes the guard in a Python child refused and logged to ``log``, from byte ``start`` on.

    Each line holds the event, the path, the test and the child's command
    line, separated by tabs.
    """
    if not log.exists():
        return []
    with log.open("rb") as handle:
        handle.seek(start)
        lines = handle.read().decode("utf-8", errors="replace").splitlines()
    return [record for record in map(_child_record, lines) if record is not None]


def _child_record(line: str) -> Record | None:
    """One line of a child's log as a record, or None when it names no path."""
    event, path, test, command = [*line.split("\t", 3), "", "", "", ""][:4]
    if not path:
        return None
    return Record(event, path, None if test == "outside any test" else test, child=True, command=command)


def read_child_log(log: Path) -> None:
    """Record every write the guard in a Python child refused and logged to ``log``."""
    _RECORDS.extend(child_records(log))


def records() -> list[Record]:
    """A copy of the writes recorded so far, for a test that drives the report."""
    return list(_RECORDS)


def render(day: date | None = None) -> str:
    """The report text, naming every write and its test, or saying none were.

    The second line names the day the session ran, in UTC, so a count across
    many saved reports can add them up by day (issue #5024).
    """
    when = day or datetime.now(UTC).date()
    lines = [_HEADING, f"{DATE_LINE}{when.isoformat()}", *_snapshot_only_lines()]
    if not _RECORDS:
        lines.append(_NONE_LINE)
    else:
        lines.append("These files were created or changed while the session ran:")
        lines += [_line(record) for record in _RECORDS]
    lines.append(f"{UNPINNED_LINE}{len(unpinned())}")
    lines.append(f"{TOTAL_LINE}{len(snapshot_only())}")
    return "\n".join(lines)


def unpinned() -> list[Record]:
    """The snapshot-only changes still left with more than one suspect (issue #5127).

    A change put down to one writer, by its git run or by one child's lifetime,
    is pinned and left out; what remains is the leak a mount sandbox would decide.
    """
    return [record for record in snapshot_only() if not record.writer and len(suspect_names(record)) > 1]


def snapshot_only() -> list[Record]:
    """The changes only the folder snapshot saw: no write hook recorded them (issue #4922).

    A child that is not Python, such as ``git`` or a shell script, writes past
    every hook, so these are the leaks that decide whether DEL-R38 needs a
    mount sandbox.
    """
    return [record for record in _RECORDS if record.outside]


def _snapshot_only_lines() -> list[str]:
    """The count of snapshot-only changes, always present, then each with its suspects."""
    found = snapshot_only()
    known = len([record for record in found if record.known_writer])
    lines = [f"snapshot only: {len(found)} changes"]
    for record in found:
        lines.append(f"  - {record.event}  {record.path}  ({_who(record)}){_starters(record)}")
        lines += [f"      started: {command}" for command in record.commands]
        lines += rerun_lines(record)
        lines += alone_lines(record)
    return [*lines, split_line(len(found), known)]


def alone_lines(record: Record) -> list[str]:
    """One command per suspect, each running it alone with the folder snapshot on (issue #5202).

    The suite's folder guard is always on, so the real writer's command fails
    on the change and every other suspect's passes. A known writer needs none.
    """
    names = suspect_names(record)
    if record.known_writer or not names:
        return []
    lines = [ALONE_HEADING]
    for name in names:
        lines += _wrapped([ALONE_COMMAND, shlex.quote(name)], "        ")
    return lines


def split_line(total: int, known: int) -> str:
    """How many snapshot-only changes have a known writer and how many only suspects (issue #5167)."""
    split = f"{known} with a known writer, {total - known} with suspects"
    return f"{total} changes seen only by the snapshot: {split}"


def rerun_lines(record: Record) -> list[str]:
    """The command that reruns a change's suspects alone, wrapped to 80 columns (issue #5083).

    A change with one named writer, or fewer than two suspects, needs no rerun.
    """
    names = suspect_names(record)
    if record.writer or len(names) < 2:
        return []
    return _wrapped([RERUN_COMMAND, *map(shlex.quote, [record.path, *names])])


def suspect_names(record: Record) -> list[str]:
    """Every test that may have made a snapshot-only change, as a list, empty when none was found."""
    return [name for name in _all_suspects(record).split(", ") if name != _NO_SUSPECT]


def _wrapped(words: list[str], indent: str = "  ") -> list[str]:
    """``words`` as shell lines of at most 80 columns, each but the last ending in a backslash."""
    lines, current = [], indent + words[0]
    for word in words[1:]:
        if len(current) + len(word) + 3 > _WIDTH:
            lines.append(current + " \\")
            current = indent + "    " + word
        else:
            current += " " + word
    return [*lines, current]


def _who(record: Record) -> str:
    """The one test that wrote a snapshot-only change and the others, or every suspect and why."""
    if record.known_writer:
        return f"writer: {record.writer}"
    if record.found_by_rerun:
        return f"written by {record.writer} (found by rerun)"
    everyone = _all_suspects(record)
    single = _single_starter(record)
    if single:
        return single
    if record.writer:
        others = [name for name in everyone.split(", ") if name not in (record.writer, _NO_SUSPECT)]
        return f"wrote: {record.writer}; also running: {', '.join(others) or 'none'}"
    why = f"; not narrowed: {record.unnamed_why}" if record.unnamed_why else ""
    return f"{_real_home_first(record) or 'suspects: ' + everyone}{why}"


#: How the report marks a suspect whose child ran with the operator's real ``HOME`` (issue #5154).
REAL_HOME_MARK = "real home"


def _real_home_first(record: Record) -> str:
    """The suspects with the real-home ones first and marked, one of them named as writer; or nothing.

    Most children find a throwaway home through the environment, so a child
    that still had the operator's own ``HOME`` is the likely writer.
    """
    if not record.real_home:
        return ""
    marked = [f"{name} ({REAL_HOME_MARK})" for name in sorted(record.real_home)]
    rest = [name for name in suspect_names(record) if name not in record.real_home]
    if len(marked) == 1:
        return f"writer: {marked[0]}; other suspects: {', '.join(rest) or 'none'}"
    return "suspects: " + ", ".join([*marked, *rest])


def _single_starter(record: Record) -> str:
    """``written by <test> (child: <program>)`` when the writer is the only starter (issue #5050)."""
    if len(record.starters) != 1 or not record.writer:
        return ""
    test, _, program = record.starters[0].partition(" (")
    if test != record.writer:
        return ""
    return f"written by {test} (child: {program.removesuffix(')')})"


def _starters(record: Record) -> str:
    """The tests that started a non-Python child before a change, or nothing."""
    if not record.starters:
        return ""
    return "  (started a non-Python child: " + ", ".join(record.starters) + ")"


def _all_suspects(record: Record) -> str:
    """Every test that may have made a snapshot-only change, or that none was found.

    The suspects are the tests whose child was alive when it was found, every
    test running on any worker meanwhile, and the test the change was found in.
    """
    named = {*record.suspects, *record.candidates}
    if record.test is not None:
        named.add(record.test)
    return ", ".join(sorted(named)) or _NO_SUSPECT


def _line(record: Record) -> str:
    """One report line: the write, its path, its test, and how it was seen."""
    at = record.test if record.test is not None else "outside any test"
    line = f"  - {record.event}  {record.path}  (while {at} ran)"
    if len(record.candidates) > 1:
        line += "  (tests running on any worker: " + ", ".join(record.candidates) + ")"
    if record.child:
        return f"{line}  [{_CHILD_MARK}]" + (f"  (child: `{record.command}`)" if record.command else "")
    if not record.outside:
        return line
    return f"{line}  [{_OUTSIDE_MARK}]  ({_suspects(record.suspects, record.writer)})"


def _suspects(suspects: tuple[str, ...], writer: str = "") -> str:
    """The suspects of a change found by comparing the folders, its one live writer, or none found."""
    if not suspects:
        return _NO_SUSPECT
    if suspects == (writer,):
        return f"writer, the only live child carried its name: {writer}"
    return "suspect, a child of it was alive: " + ", ".join(suspects)


def report_file(folder: Path) -> Path:
    """The report's path inside a session's temporary folder."""
    return folder / REPORT_FILENAME
