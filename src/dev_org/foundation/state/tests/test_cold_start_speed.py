"""``status``, ``next`` and ``show`` answer within 5 seconds from a cold start (CLI-R45, issue #5615).

``dev-org status`` once took 52 seconds, and nothing would have noticed if a
slow read had come back. Each command is started here as an operator starts
it: a new process, with nothing kept from an earlier call, against a made-up
board of 500 open issues in a temporary folder.

A stand-in ``gh`` serves the board, so the commands take their real path to
GitHub's answers without reaching GitHub. Where a test database is set, as in
CI, the durable log also holds an attempt for every issue, since reading that
log once for each issue is one way the time grows with the backlog.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import _pg
import psycopg
import pytest
from conftest import in_operator_folder

from dev_org.entries.commands.status import gather
from dev_org.foundation.state.models import Attempt, Task
from dev_org.foundation.state.pg.pg_store import PostgresStore
from dev_org.foundation.support.hub_repo import DEFAULT_REPOSITORY
from dev_org.model.board.board import BoardIssue

#: The longest a command may take, in seconds (CLI-R45).
LIMIT_S = 5.0
#: How many open issues the made-up board holds.
ISSUES = 500
#: The issue ``show`` is asked about. It waits for the last issue on the board.
SHOWN = 1
#: A slow command gets this many starts, since a busy machine's load comes in bursts.
STARTS = 3
#: When a command is ended, so one that hangs still fails with its name.
GIVE_UP_S = 60.0

STATUS = ("status",)
NEXT = ("next",)
SHOW = ("show", str(SHOWN))
COMMANDS = pytest.mark.parametrize("command", [STATUS, NEXT, SHOW], ids=" ".join)

#: What each command prints only when it has read every issue on the board.
#: ``show`` finds #500 open in the list of open numbers, so it waits for it.
READ_ALL = {
    STATUS: f"NEXT {ISSUES - 1} ready, 1 waiting",
    NEXT: f"the other {ISSUES - 1} open issues",
    SHOW: f"waiting for #{ISSUES} to merge",
}

#: How each command ends when no durable log can be read. ``status`` and
#: ``next`` still answer from the board, but name the lost log and exit 3 (CLI-R18).
EXIT_WITHOUT_LOG = {STATUS: 3, NEXT: 3, SHOW: 0}

#: Starts the command line, as the installed ``dev-org`` script does.
START = "import sys; from dev_org.cli import main; sys.exit(main())"

#: The same start, noting each file opened, program started and address called.
WATCHED_START = f"""
import os, sys
notes = os.open("watched", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
def watch(event, args):
    if event == "open" and isinstance(args[0], (str, bytes)):
        os.write(notes, f"open {{os.path.realpath(os.fsdecode(args[0]))}}\\n".encode())
    elif event == "subprocess.Popen":
        os.write(notes, f"start {{args[0]}}\\n".encode())
    elif event in ("socket.connect", "socket.getaddrinfo"):
        os.write(notes, f"call {{args[1:]}}\\n".encode())
sys.addaudithook(watch)
{START}
"""

#: Answers the reads the three commands make, and notes and refuses any other.
STAND_IN_GH = """#!/bin/sh
cd "$(dirname "$0")/.." || exit 1
case "$*" in
  "issue list "*"--state open "*"--json number") cat numbers.json ;;
  "issue list "*"--state open "*) cat board.json ;;
  "issue view "*"--json number,title,labels,body,state") cat "issue-$3.json" ;;
  "pr list "*"--json "*) echo "[]" ;;
  "pr list "*) ;;
  "api graphql "*) echo '{"data": {"repository": {}}}' ;;
  *) echo "$*" >> refused; echo "the stand-in gh has no answer" >&2; exit 1 ;;
esac
"""


@dataclass(frozen=True)
class Board:
    """The made-up board: its folder, and the environment a command runs in."""

    folder: Path
    env: dict[str, str]

    def noted(self, name: str) -> list[str]:
        """The lines the stand-in ``gh`` or the watched start wrote to one file."""
        path = self.folder / name
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


@dataclass(frozen=True)
class Run:
    """One command run in a new process: how long it took and what it said."""

    seconds: float
    code: int
    out: str
    err: str


def _issue(number: int) -> dict[str, object]:
    """One open, ready issue; the shown one waits for the last on the board."""
    waits = f"#{ISSUES}" if number == SHOWN else "nothing"
    body = (
        f"## Why\n\nMade-up issue {number}.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
        f"## Expected files\n\n- src/made_up_{number}.py\n\n## Depends on\n\n- {waits}\n"
    )
    return {
        "number": number,
        "title": f"Made-up issue {number}",
        "labels": [{"name": "ready"}, {"name": f"prio:{number % 4}"}],
        "body": body,
        "author": {"login": DEFAULT_REPOSITORY.split("/", maxsplit=1)[0]},
        "state": "OPEN",
    }


def _write_json(path: Path, answer: object) -> None:
    path.write_text(json.dumps(answer), encoding="utf-8")


def _write_board(folder: Path) -> None:
    """The answers the stand-in ``gh`` gives, and the stand-in itself."""
    issues = [_issue(number) for number in range(1, ISSUES + 1)]
    _write_json(folder / "board.json", issues)
    _write_json(folder / "numbers.json", [{"number": issue["number"]} for issue in issues])
    for issue in issues:
        _write_json(folder / f"issue-{issue['number']}.json", issue)
    stand_in = folder / "bin" / "gh"
    stand_in.parent.mkdir()
    stand_in.write_text(STAND_IN_GH, encoding="utf-8")
    stand_in.chmod(0o755)


def _environment(folder: Path) -> dict[str, str]:
    """Only what a command needs, with every folder under ``folder``.

    The suite's write guard for child processes is the one thing passed on.
    """
    guard = {name: value for name, value in os.environ.items() if name.startswith("DEVORG_CHILD_GUARD_")}
    home = folder / "home"
    return guard | {
        "PATH": f"{folder / 'bin'}:/usr/bin:/bin",
        "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "TMUX_TMPDIR": str(home),
        "GH_TOKEN": "made-up",
        "LC_ALL": "C.UTF-8",
    }


@pytest.fixture
def board(tmp_path: Path) -> Board:
    """A board of 500 open issues, with no durable log to read."""
    (tmp_path / "home").mkdir()
    _write_board(tmp_path)
    return Board(folder=tmp_path, env=_environment(tmp_path))


def _fill_log(dsn: str) -> None:
    """An attempt that ended two days ago, for every issue on the board."""
    ended = datetime.now(UTC) - timedelta(days=2)
    began = ended - timedelta(minutes=20)
    with psycopg.connect(dsn) as conn:
        store = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(dsn))
        with store.atomic():
            for number in range(1, ISSUES + 1):
                task_id = f"t-GH-{number}"
                store.save_task(Task(id=task_id, organization_id="o", project_id="p", title="Made up"))
                store.save_attempt(
                    Attempt(
                        id=f"a-{number}",
                        task_id=task_id,
                        status="completed",
                        started_at=began,
                        ended_at=ended,
                    )
                )


def _waited_for_processor(pid: int) -> float:
    """The seconds ``pid`` was ready to run but other programs held the processors; 0 off Linux.

    Beside the full suite that wait is most of the wall clock, and it is the
    machine's time, not the command's. Sleeping, and waiting for GitHub or
    the database, still count.
    """
    try:
        fields = Path(f"/proc/{pid}/schedstat").read_text(encoding="ascii").split()
    except OSError:
        return 0.0
    return int(fields[1]) / 1e9


def _seconds_until_end(process: subprocess.Popen[str], began: float) -> float:
    """How long ``process`` took from ``began``, ending it when it hangs."""
    # WNOWAIT leaves the ended process in Linux's table, where its wait can still be read.
    look = os.WEXITED | os.WNOWAIT | os.WNOHANG
    while os.waitid(os.P_PID, process.pid, look) is None:
        if time.monotonic() - began > GIVE_UP_S:
            process.kill()
            return GIVE_UP_S
        time.sleep(0.01)
    return time.monotonic() - began - _waited_for_processor(process.pid)


def _run(board: Board, command: tuple[str, ...], *, start: str = START) -> Run:
    """Run one command in a new process, timed from its start to its end."""
    out, err = board.folder / "out", board.folder / "err"
    with out.open("w") as out_file, err.open("w") as err_file:
        began = time.monotonic()
        with subprocess.Popen(
            [sys.executable, "-c", start, *command],
            env=board.env,
            cwd=board.folder,
            stdout=out_file,
            stderr=err_file,
            text=True,
        ) as process:
            seconds = _seconds_until_end(process, began)
    return Run(seconds, process.returncode, out.read_text("utf-8"), err.read_text("utf-8"))


def _hold_to(limit_s: float, board: Board, command: tuple[str, ...]) -> Run:
    """The command's first run within the limit; fails when every start takes longer."""
    fastest = float("inf")
    for _ in range(STARTS):
        run = _run(board, command)
        if run.seconds <= limit_s:
            return run
        fastest = min(fastest, run.seconds)
    return pytest.fail(
        f"`dev-org {' '.join(command)}` took {fastest:.1f} seconds from a cold start "
        f"with {ISSUES} open issues on the board; the limit is {limit_s:g} seconds (CLI-R45)"
    )


def _assert_read_whole_board(run: Run, board: Board, command: tuple[str, ...], *, code: int = 0) -> None:
    """The command ended with ``code``, its answer needs all 500 issues, and it asked nothing unforeseen."""
    assert run.code == code, run.err
    assert READ_ALL[command] in run.out, run.out
    assert board.noted("refused") == []


@pytest.mark.speed
@COMMANDS
def test_each_command_answers_within_five_seconds_from_a_cold_start(
    board: Board, command: tuple[str, ...]
) -> None:
    run = _hold_to(LIMIT_S, board, command)
    _assert_read_whole_board(run, board, command, code=EXIT_WITHOUT_LOG[command])


@pytest.mark.speed
@COMMANDS
def test_each_command_stays_within_the_limit_when_the_log_knows_every_issue(
    board: Board, command: tuple[str, ...], pg_test_dsn: str | None
) -> None:
    if pg_test_dsn is None:
        pytest.skip(_pg.SKIP_REASON)
    _fill_log(pg_test_dsn)
    board.env["DEVORG_PG_DSN"] = pg_test_dsn
    run = _hold_to(LIMIT_S, board, command)
    _assert_read_whole_board(run, board, command)
    assert "unreachable" not in run.out


def test_a_slow_command_fails_with_its_name_its_seconds_and_the_number_of_issues(board: Board) -> None:
    """No start takes 0 seconds, so a limit of 0 is always passed."""
    with pytest.raises(pytest.fail.Exception) as failure:
        _hold_to(0, board, SHOW)
    said = str(failure.value)
    assert "`dev-org show 1`" in said
    assert re.search(r"took [1-9]\d*\.\d seconds|took 0\.[1-9] seconds", said)
    assert "500 open issues" in said


@COMMANDS
def test_each_command_reads_the_500_issues_and_nothing_of_the_operators(
    board: Board, command: tuple[str, ...]
) -> None:
    run = _run(board, command, start=WATCHED_START)
    _assert_read_whole_board(run, board, command, code=EXIT_WITHOUT_LOG[command])
    noted = [line.split(" ", maxsplit=1) for line in board.noted("watched")]
    programs = {what for kind, what in noted if kind == "start" and Path(what).name == "gh"}
    assert programs == {str(board.folder / "bin" / "gh")}
    assert [what for kind, what in noted if kind == "call"] == []
    opened = [what for kind, what in noted if kind == "open"]
    assert opened, "the watch noted no opened file, so it proves nothing"
    assert [path for path in opened if in_operator_folder(path)] == []


@dataclass
class CountingLog:
    """A log with one task and attempt per issue, counting how often all tasks are read."""

    reads: list[str] = field(default_factory=list)

    def all_tasks(self) -> list[Task]:
        self.reads.append("all_tasks")
        return [Task(id=f"t-GH-{n}", organization_id="o", project_id="p", title="t") for n in range(1, 6)]

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        return [Attempt(id=f"a-{task_id}", task_id=task_id, status="failed")]


def test_the_overview_reads_the_stored_tasks_once_however_many_issues_are_open() -> None:
    """One read of all tasks for each open issue took 13 seconds with 500 issues."""
    log = CountingLog()
    issues = [BoardIssue(external_id=str(n), title="t", labels=frozenset({"ready"})) for n in range(1, 6)]
    blocks = vars(gather)["_classify"](issues, log, now=datetime.now(UTC))
    assert [attempt.id for _, attempt, _ in blocks["next"]] == [f"a-t-GH-{n}" for n in range(1, 6)]
    assert log.reads == ["all_tasks"]
