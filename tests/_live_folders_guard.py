"""The suite's guard on dev-org's two real folders (DEL-R38, BOX-R7, issue #4830).

The audit hook in ``conftest.py`` refuses a write the test process makes in
the operator's folders, but a subprocess a test starts slips past it. This
guard catches what is left: it notes every file under the real config and
state folders before a test, compares after it, and fails the test that
created, changed or removed one, naming the test and the path.

It is a pytest plugin of its own, so ``conftest.py`` loads it and a test can
load it alone in a run of its own, in a parallel worker (``-n``).

Two kinds of folder inside the watched ones are not walked: the suite's own
working copy and temporary folder (a delivery's checkout and scratch lie in
the state folder), and any git checkout, which holds code, never a setting
or a record.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

import _running_tests
import child_process_starts
import git_runs
import leak_rerun
import live_state_writes
import pytest
from _pytest.junitxml import xml_key

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator

#: What a file looked like: its size and its last change, in nanoseconds.
Stamp = tuple[int, int]


def live_folders() -> tuple[str, ...]:
    """dev-org's real config and state folders, as the settings name them.

    The folders under the home are watched only when no setting moves them:
    a run pointed at a sandbox leaves the home to the live loop beside it.
    """
    named = {forms.config_dir(), forms.state_dir()}
    return tuple(sorted({os.path.realpath(path) for path in named}))


def watched(folders: tuple[str, ...], suite_dir: str) -> tuple[str, ...]:
    """The folders to watch: none when the suite's own working copy lies inside one.

    A delivery's working copy lies in the real state folder only when pytest
    runs straight in a shell beside the live loop, which writes both folders
    all the time; ``dev-org check`` and CI give the suite a home of its own.
    The audit hook in ``conftest.py`` still refuses the test process's writes.
    """
    if any(_within(suite_dir, folder) for folder in folders):
        return ()
    return tuple(folder for folder in folders if not _within(folder, suite_dir))


def _within(path: str, folder: str) -> bool:
    """Whether ``path`` is ``folder`` or lies below it.

    A folder the settings name inside the suite's own working copy is the
    check's sandbox (``.devorg-sandbox``), which the suite's tests may write.
    """
    return path == folder or path.startswith(folder + os.sep)


#: The subtrees left out: the suite's own working copy and temporary folder.
_SUITE_DIR = os.path.realpath(Path.cwd())
_LEFT_OUT = frozenset({_SUITE_DIR, os.path.realpath(tempfile.gettempdir())})

#: The folders watched, fixed at import, before any test points the settings
#: at a folder of its own.
FOLDERS = watched(live_folders(), _SUITE_DIR)


#: How many folder levels are walked. Settings and records lie in the top
#: levels; below, a folder's own stamp still shows a file created or removed
#: in it, and a walk of every kept working copy took nine seconds a test.
DEPTH = 3

#: Subfolders the walk leaves alone: ``log`` belongs to the log guard, and
#: ``quality`` holds the measure of a commit, which any run of the measure
#: may keep; its writer in the suite is still unknown (issue #4838).
_UNWATCHED = frozenset({"log", "quality"})


def _stamp(entry: os.DirEntry[str]) -> Stamp | None:
    """An entry's size and last change, or None when it went away meanwhile."""
    try:
        stat = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    return (stat.st_size, stat.st_mtime_ns)


def _walk(folder: str, taken: dict[str, Stamp], depth: int) -> None:
    """Add every entry under ``folder`` to ``taken``, skipping the subtrees left out.

    A direct ``log`` subfolder holds the operator's live log, which the log
    guard owns (LOG-R9, ``no_test_writes_the_operators_log``); the walk leaves
    it alone so a loop appending there is not blamed on a test, and the two
    guards do not watch the same files twice.
    """
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    if any(entry.name == ".git" for entry in entries):
        return
    for entry in entries:
        is_folder = entry.is_dir(follow_symlinks=False)
        if is_folder and entry.path in _LEFT_OUT:
            continue
        if is_folder and entry.name in _UNWATCHED:
            continue
        stamp = _stamp(entry)
        if stamp is not None:
            taken[entry.path] = stamp
        if is_folder and depth > 1:
            _walk(entry.path, taken, depth - 1)


def snapshot(folders: tuple[str, ...] = FOLDERS) -> dict[str, Stamp]:
    """Every file and folder under the folders, down to ``DEPTH``, with its stamp."""
    taken: dict[str, Stamp] = {}
    for folder in folders:
        _walk(folder, taken, DEPTH)
    return taken


def changes(before: dict[str, Stamp], after: dict[str, Stamp]) -> list[str]:
    """What changed between two snapshots, one line per path, in a fixed order."""
    lines = [f"created {path}" for path in after if path not in before]
    lines += [f"removed {path}" for path in before if path not in after]
    lines += [f"changed {path}" for path in before if path in after and before[path] != after[path]]
    return sorted(lines, key=lambda line: line.split(" ", 1)[1])


#: The variable every child of a test carries: the id of the test that started it.
CHILD_TEST_ENV = "DEVORG_CHILD_GUARD_TEST"


def _child_test(environ: Path) -> str | None:
    """The test id one process carries in its starting environment, or None."""
    try:
        data = environ.read_bytes()
    except OSError:
        return None
    prefix = CHILD_TEST_ENV.encode() + b"="
    for item in data.split(b"\0"):
        if item.startswith(prefix):
            return item[len(prefix) :].decode(errors="replace") or None
    return None


def live_child_tests(proc: Path | None = None) -> tuple[str, ...]:
    """Every test id a live process other than this one carries, sorted (issue #4914).

    ``/proc/<pid>/environ`` holds the environment a process started with, so a
    worker that sets the variable on itself is not listed, while every child it
    started since is. Without ``/proc`` nothing is found.
    """
    own = str(os.getpid())
    found: set[str] = set()
    for entry in (proc or Path("/proc")).glob("[0-9]*"):
        test = None if entry.name == own else _child_test(entry / "environ")
        if test:
            found.add(test)
    return tuple(sorted(found))


def report_changes(
    test: str,
    before: dict[str, Stamp],
    after: dict[str, Stamp],
    candidates: tuple[str, ...] = (),
    suspects: tuple[str, ...] = (),
) -> list[str]:
    """What changed, each change also added to the session report (DEL-R38).

    ``candidates`` are the tests running on any worker while it appeared (issue #4905);
    ``suspects`` are the tests whose children were alive when it was found (issue #4914).
    """
    found = changes(before, after)
    for line in found:
        event, path = line.split(" ", 1)
        live_state_writes.record_outside(event, path, test, candidates, suspects)
    return found


def message(test: str, found: list[str], candidates: tuple[str, ...]) -> str:
    """The failure text: the changes, and with others running, the worker and every candidate."""
    text = f"{test} touched dev-org's real folders (DEL-R38, BOX-R7): " + "; ".join(found)
    if tuple(candidates) not in ((), (test,)):
        running = ", ".join(candidates)
        text += f"; seen by worker {_running_tests.WORKER}, tests running on any worker then: {running}"
    return text + "; give the test folders of its own through dev_org.foundation.state.forms"


@pytest.fixture(autouse=True)
def dev_orgs_own_folders_are_left_alone(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail the test that created, changed or removed a file in dev-org's real folders."""
    test = request.node.nodeid
    began = time.time_ns()
    _running_tests.mark("start", test, began)
    before = snapshot()
    yield
    child_process_starts.finish(test)
    after = snapshot()
    candidates = tuple(_running_tests.running_between(test, began, time.time_ns()))
    _running_tests.mark("end", test, time.time_ns())
    found, text = judge(test, before, after, candidates)
    if found:
        pytest.fail(text)


def judge(
    test: str, before: dict[str, Stamp], after: dict[str, Stamp], candidates: tuple[str, ...]
) -> tuple[list[str], str]:
    """The changes between two snapshots, recorded with every suspect, and the failure text.

    The suspects are the tests whose child is still alive (issue #4914) and the
    tests that started a non-Python child since the last clean snapshot (issue #4990),
    with the programs their Python children started in turn (issue #5023).
    The commands those tests started are listed under each change (issue #5005).
    When a change's time fits one suspect child's lifetime, that test is named
    as its writer (issue #5061).
    """
    lives = child_process_starts.lifetimes()
    gits = git_runs.take()
    journal = [*gits, *git_runs.take_journal()]
    real_home = child_process_starts.take_real_home()
    taken = tuple(sorted({*child_process_starts.take(), *child_process_starts.take_child_starts()}))
    commands = child_process_starts.take_commands()
    if before == after:
        return [], ""
    live = live_child_tests()
    found = report_changes(test, before, after, candidates, live)
    paths = [line.split(" ", 1)[1] for line in found]
    live_state_writes.name_starters(paths, taken)
    live_state_writes.name_real_home(paths, real_home)
    name_commands(paths, after, commands, journal)
    text = message(test, found, candidates)
    if taken:
        text += "; tests that started a non-Python child since the last clean snapshot: " + ", ".join(taken)
    named = _name_writers(after, paths, lives, live)
    named = [git_writer(path, gits) or pair for path, pair in zip(paths, named, strict=True)]
    return found, text + _writer_text(named, {test, *candidates, *live, *(life.test for life in lives)})


def name_commands(
    paths: list[str], after: dict[str, Stamp], commands: tuple[str, ...], runs: list[git_runs.GitRun]
) -> None:
    """List under each change the commands started since the last check and before the change.

    These are the commands a Python child started (issue #5005), then each
    journalled ``git`` and shell run that started before the change, with
    its test, arguments and times (issue #5020).
    """
    for path in paths:
        changed_at = after[path][1] if path in after else None
        live_state_writes.name_commands([path], (*commands, *git_runs.started_by(runs, changed_at)))


def _name_writers(
    after: dict[str, Stamp],
    paths: list[str],
    lives: list[child_process_starts.Lifetime],
    live: tuple[str, ...],
) -> list[tuple[str, str]]:
    """The writer of each change, or why none was named, also added to the session report.

    When the lifetimes name nobody and exactly one live child carries a test's
    name, that test is the writer (issue #5128).
    """
    known = {life.test for life in lives}
    unknown = tuple(test for test in live if test not in known)
    named = []
    for path in paths:
        changed_at = after[path][1] / 1e9 if path in after else None
        writer, why = child_process_starts.writer(changed_at, lives, unknown)
        if not writer and len(live) == 1:
            writer, why = live[0], ""
        live_state_writes.name_writer(path, writer, why)
        named.append((writer, why))
    return named


def git_writer(path: str, gits: list[git_runs.GitRun]) -> tuple[str, str] | None:
    """Name the test whose wrapped ``git`` or shell ran in or above ``path`` as its writer.

    A ``git`` run names it since issue #5090, a logged shell run since issue #5193.
    """
    writer = git_runs.writer(path, gits)
    if not writer:
        return None
    live_state_writes.name_known_writer(path, writer)
    return writer, ""


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: object) -> None:
    """Add the unexplained writes and settings reads a finished parallel worker counted to the controller's."""
    output = getattr(node, "workeroutput", {})
    live_state_writes.add_worker_unexplained(int(output.get(live_state_writes.UNEXPLAINED_PROPERTY, 0)))
    live_state_writes.add_worker_reads(output.get(live_state_writes.READS_PROPERTY, []))


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    """Rerun the suspects of a change no writer was named for, then hand the unexplained writes on.

    The rerun comes first, so a writer it finds is left out of the count: a
    worker hands the count to its controller, the controller to the JUnit file.
    """
    leak_rerun.rerun_unpinned()
    count = live_state_writes.unexplained_count()
    output = getattr(session.config, "workeroutput", None)
    if output is not None:
        output[live_state_writes.UNEXPLAINED_PROPERTY] = count
        output[live_state_writes.READS_PROPERTY] = live_state_writes.reads()
        return
    junit = session.config.stash.get(xml_key, None)
    if junit is not None:
        junit.add_global_property(live_state_writes.UNEXPLAINED_PROPERTY, str(count))


def _writer_text(named: list[tuple[str, str]], everyone: set[str]) -> str:
    """The failure text's last part: the one writer and the others, or why every suspect stays."""
    writers = {writer for writer, _why in named}
    if len(writers) == 1 and "" not in writers:
        (writer,) = writers
        others = ", ".join(sorted(everyone - writers)) or "none"
        return f"; wrote: {writer}; also running: {others}"
    reasons = "; ".join(sorted({why for _writer, why in named if why})) or "the changes fit different tests"
    return f"; could not name one writer: {reasons}"
