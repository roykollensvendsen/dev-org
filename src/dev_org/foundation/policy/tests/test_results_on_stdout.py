"""Results go to stdout, errors to stderr, on every command (CLI-R5).

A script that reads ``dev-org status --json`` or pipes ``dev-org next`` into
another program breaks when the result lands on stderr, or when an error is
mixed into it. These tests run the real parser and the real commands of the
command table (CLI-R30) in this process, against a test board held at the
commands' own seams, and read the two streams apart.

The suite's own guards already give each test its own home folder and refuse
a real ``gh``, a push, or a write to the operator's folders (DEL-R38). The
last test also records every program a command starts, and fails on an
engine or on GitHub.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.narrow_records import StatusOnly

from dev_org import cli
from dev_org.entries.commands import next as next_module
from dev_org.entries.commands import status as status_module
from dev_org.foundation.policy.owner_only import ENGINE_REFUSED, command_class
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service.board.stored_board_wiring import BoardRead

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The moment every view is read.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

#: The one issue on the test board: ready, with a priority and its files.
ISSUE = BoardIssue(
    external_id="12",
    title="An empty cart says so",
    labels=frozenset({"ready", "prio:2"}),
    body="## Expected files\n\n- src/shop/cart.py\n",
)

#: A body that passes the issue check, for ``issue-check --file``.
GOOD_BODY = (
    "## Why\n\nAn empty cart shows nothing, so a buyer thinks the page broke.\n\n"
    "## Acceptance criteria\n\n- [ ] 1. An empty cart says it is empty.\n\n"
    "## Expected files\n\n- src/shop/cart.py\n\n## Depends on\n\n- nothing\n"
)

#: Commands that give a result against the test board, one argument list each.
#: The rest of the table needs a running loop, a session, the log store or
#: GitHub itself, and is covered by the refusal tests below.
RESULTS: tuple[tuple[str, ...], ...] = (
    ("commands",),
    ("commands", "--json"),
    ("completion",),
    ("docs",),
    ("inbox",),
    ("inbox", "--json"),
    ("lessons",),
    ("log",),
    ("losses",),
    ("losses", "--json"),
    ("model",),
    ("modules",),
    ("next",),
    ("node",),
    ("status",),
    ("status", "--json"),
    ("tests",),
    ("who",),
    ("issue-check", "--file", "{body}"),
)

#: Commands refused for a missing argument, each with the words it lacks.
MISSING_ARGUMENT: tuple[tuple[str, ...], ...] = (
    ("coverage",),
    ("issue-check",),
    ("iteration",),
    ("lookup", "issue"),
    ("move",),
    ("project",),
    ("ready-check",),
    ("session",),
    ("show",),
    ("spec-check",),
    ("transcript",),
)

#: The commands an engine session may never run (DEL-R23).
STEER_OR_DECIDE = tuple(name for name in cli.COMMANDS if command_class(name) in ENGINE_REFUSED)

#: The stderr lines a result may carry: warnings and hints, and their detail.
ALLOWED_ON_STDERR = ("warning:", "hint:", " ")

#: Words in a started program that mean an engine or GitHub.
FORBIDDEN_PROGRAMS = frozenset({"gh", "claude", "codex", "opencode", "ssh"})


@pytest.fixture
def test_board(monkeypatch: pytest.MonkeyPatch) -> None:
    """One board with one ready issue, an empty log, and a fixed clock."""
    monkeypatch.setattr(status_module, "_board", lambda _repo: [ISSUE])
    monkeypatch.setattr(status_module, "_store", StatusOnly)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(next_module, "_board", lambda _repo: BoardRead([ISSUE]))
    monkeypatch.setattr(next_module, "_store", object)
    monkeypatch.setattr(next_module, "_in_flight", lambda _issues, _store: {})
    monkeypatch.setattr(next_module, "_now", lambda: NOW)


def _argv(words: tuple[str, ...], tmp_path: Path) -> list[str]:
    """The argument list, with ``{body}`` replaced by a written issue body."""
    body = tmp_path / "body.md"
    body.write_text(GOOD_BODY, encoding="utf-8")
    return [str(body) if word == "{body}" else word for word in words]


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """The exit code, stdout and stderr of one ``dev-org`` run."""
    capsys.readouterr()
    code = cli.main(argv)
    streams = capsys.readouterr()
    return code, streams.out, streams.err


def _stray_lines(err: str) -> list[str]:
    """The stderr lines that are neither a warning, a hint, nor their detail."""
    return [line for line in err.splitlines() if line and not line.startswith(ALLOWED_ON_STDERR)]


@pytest.mark.usefixtures("test_board")
@pytest.mark.parametrize("words", RESULTS, ids=" ".join)
def test_a_result_is_on_stdout_and_stderr_holds_only_warnings(
    words: tuple[str, ...], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: the result is on stdout; stderr holds warnings and hints only."""
    code, out, err = _run(_argv(words, tmp_path), capsys)
    assert code == 0, err
    assert out.strip(), f"dev-org {' '.join(words)} printed no result on stdout"
    assert _stray_lines(err) == []
    if "--json" in words:
        json.loads(out)


def _assert_refused(code: int, out: str, err: str) -> None:
    """A refusal: a nonzero code, nothing on stdout, and an ``error:`` on stderr."""
    assert code != 0
    assert out == ""
    assert err.startswith("error:"), err


@pytest.mark.parametrize("name", cli.COMMANDS)
def test_an_unknown_option_is_refused_on_stderr_alone(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2: every command of the table refuses an option it lacks on stderr."""
    _assert_refused(*_run([name, "--no-such-option"], capsys))


@pytest.mark.parametrize("words", MISSING_ARGUMENT, ids=" ".join)
def test_a_missing_argument_is_refused_on_stderr_alone(
    words: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: a command that lacks what it needs says so on stderr alone."""
    _assert_refused(*_run(list(words), capsys))


@pytest.mark.parametrize("name", STEER_OR_DECIDE)
def test_a_command_refused_inside_an_engine_says_so_on_stderr_alone(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: a steer or decide command an engine runs is refused on stderr alone."""
    monkeypatch.setenv(ATTEMPT_ENV, "a-t-GH-12-test")
    _assert_refused(*_run([name], capsys))


@pytest.fixture
def started_programs() -> Iterator[list[str]]:
    """The name of every program started while the test runs."""
    started: list[str] = []
    _RECORDERS.append(started)
    yield started
    _RECORDERS.remove(started)


#: The lists the audit hook fills; one per test that asks for it.
_RECORDERS: list[list[str]] = []


def _note_start(event: str, args: tuple[object, ...]) -> None:
    """Note the program of every start, for the tests that listen."""
    if not _RECORDERS or event not in {"subprocess.Popen", "os.exec", "os.posix_spawn"}:
        return
    program = Path(str(args[0])).name
    for started in _RECORDERS:
        started.append(program)


sys.addaudithook(_note_start)


@pytest.mark.usefixtures("test_board")
def test_no_run_starts_an_engine_or_reaches_github(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], started_programs: list[str]
) -> None:
    """Criterion 3: no result and no refusal starts an engine, ``gh`` or ``ssh``."""
    for words in RESULTS:
        _run(_argv(words, tmp_path), capsys)
    for words in MISSING_ARGUMENT:
        _run(list(words), capsys)
    reached = sorted(FORBIDDEN_PROGRAMS.intersection(started_programs))
    assert reached == []
