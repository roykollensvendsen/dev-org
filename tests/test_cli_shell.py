"""The shell every command prints through: grammar, streams, codes, errors.

These pin the contract of CLI-R1, CLI-R2 and CLI-R5-CLI-R8 at the shell
itself, so a later command inherits it instead of re-deciding it:

- results on stdout, notes on stderr, each note with its prefix;
- a closed stdout ends the command quietly with exit 0;
- one closed set of six exit codes, and nothing else;
- an error is at most error, why, next;
- "nothing", "could not be read" and "may not read" are three answers,
  with exit codes 0, 3 and 4;
- the issue is typed ``13`` or ``#13``, and the text is the words after it.
"""

from __future__ import annotations

import io
import json
import sys
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.cli import cli_shell
from dev_org.entries.cli.cli_shell import (
    CliError,
    Code,
    Exit,
    checked,
    hint,
    issue_arg,
    json_error,
    not_allowed,
    not_built,
    progress,
    render_error,
    result,
    run,
    spinner,
    text_arg,
    unreachable,
    usage,
    warning,
)
from dev_org.entries.commands import status as status_module

if TYPE_CHECKING:
    import argparse


def test_the_exit_codes_are_the_six_on_the_page() -> None:
    """CLI-R6: the set is closed, and each code has one meaning."""
    assert [(member.value, member.name) for member in Exit] == [
        (0, "OK"),
        (1, "FAILED"),
        (2, "USAGE"),
        (3, "UNREACHABLE"),
        (4, "NOT_ALLOWED"),
        (5, "NOT_BUILT"),
    ]


def test_a_handler_cannot_return_a_code_outside_the_six() -> None:
    """A seventh code is a programming error, not a new answer."""
    with pytest.raises(RuntimeError, match="closed set"):
        checked(7)
    assert checked(3) is Exit.UNREACHABLE


def test_results_go_to_stdout_and_notes_to_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R5: a result is stdout; a warning, hint or progress is stderr."""
    result("done: PR #21 merged")
    warning("the old name ends with this generation")
    hint("nothing is ready; mark an issue ready on the board")
    progress("reading the board")
    captured = capsys.readouterr()
    assert captured.out == "done: PR #21 merged\n"
    assert captured.err.splitlines() == [
        "warning: the old name ends with this generation",
        "hint: nothing is ready; mark an issue ready on the board",
        "reading the board",
    ]


def test_an_error_is_at_most_three_lines(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R7: error, then why when known, then one next step."""
    render_error(
        CliError(
            "nothing is running on #15, so nobody would hear this",
            why="#15 needs you: its session stopped at 08:50 to ask a question",
            next_step='dev-org answer 15 "<your answer>"',
        )
    )
    lines = capsys.readouterr().err.splitlines()
    assert lines == [
        "error: nothing is running on #15, so nobody would hear this",
        "  why:  #15 needs you: its session stopped at 08:50 to ask a question",
        '  next: dev-org answer 15 "<your answer>"',
    ]


def test_an_error_without_a_known_cause_is_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R7: why only when the cause is known."""
    render_error(usage("merge needs a pull request number", next_step="dev-org merge --help"))
    assert capsys.readouterr().err.splitlines() == [
        "error: merge needs a pull request number",
        "  next: dev-org merge --help",
    ]


def test_a_closed_stdout_ends_the_command_quietly(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI-R5: a reader such as head closing stdout gives a quiet exit 0."""
    ended: list[bool] = []

    def closed(_args: argparse.Namespace) -> int:
        raise BrokenPipeError

    monkeypatch.setitem(cli._HANDLER, "check", closed)  # noqa: SLF001 - the dispatch table is the seam
    monkeypatch.setattr(cli_shell, "end_on_closed_stdout", lambda: ended.append(True))
    assert cli.main(["check"]) == 0
    assert ended == [True]


def test_a_write_to_a_closed_stdout_raises_so_the_shell_can_end(monkeypatch: pytest.MonkeyPatch) -> None:
    """result() lets the broken pipe out; main is where it becomes exit 0."""

    class _Closed:
        def write(self, _text: str) -> int:
            raise BrokenPipeError

        def flush(self) -> None:
            raise BrokenPipeError

    monkeypatch.setattr("sys.stdout", _Closed())
    with pytest.raises(BrokenPipeError):
        result("a line nobody reads")


def test_nothing_could_not_be_read_and_may_not_read_are_three_answers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R8: 0 with a line, 3 with an error, 4 with an error."""

    def nothing(_args: object) -> int:
        result("no transcript for #17: no attempt has started")
        return Exit.OK

    def unreadable(_args: object) -> int:
        message = "the log cannot be read"
        raise unreachable(message, why="the store is unreachable")

    def forbidden(_args: object) -> int:
        message = "you may not read the transcript of #13"
        raise not_allowed(message)

    assert run(nothing, None) == Exit.OK
    assert capsys.readouterr() == ("no transcript for #17: no attempt has started\n", "")

    assert run(unreadable, None) == Exit.UNREACHABLE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: the log cannot be read\n  why:  the store is unreachable\n")

    assert run(forbidden, None) == Exit.NOT_ALLOWED
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: you may not read the transcript of #13\n"


def test_the_issue_is_typed_13_or_hash_13() -> None:
    """CLI-R1: both spellings are the same issue."""
    assert issue_arg("13", command="show") == 13
    assert issue_arg("#13", command="show") == 13


@pytest.mark.parametrize("value", [None, "", "  ", "abc", "GH-13", "#", "0", "#0", "-3"])
def test_a_missing_or_wrong_issue_is_refused_with_exit_two(value: str | None) -> None:
    """CLI-R1: anything else is a wrong form, exit 2, never a guess."""
    with pytest.raises(CliError) as refusal:
        issue_arg(value, command="show")
    assert refusal.value.exit == Exit.USAGE
    assert refusal.value.next == "dev-org show --help"


def test_the_text_is_every_word_up_to_the_option_joined_with_one_space() -> None:
    """CLI-R1: the words after the issue are the text, one space between."""
    assert text_arg(["keep", "the", "currency", "symbol"], command="say") == ("keep the currency symbol")


@pytest.mark.parametrize(
    ("words", "next_step"),
    [
        ([], "dev-org answer --help"),
        (["<your answer>"], "put your own words between the quotes"),
        (["<your words>"], "put your own words between the quotes"),
    ],
)
def test_empty_text_and_a_placeholder_are_refused_with_exit_two(words: list[str], next_step: str) -> None:
    """CLI-R1: a command copied as it stands sends nothing."""
    with pytest.raises(CliError) as refusal:
        text_arg(words, command="answer", noun="answer")
    assert refusal.value.exit == Exit.USAGE
    assert refusal.value.next == next_step


def test_no_command_runs_status(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI-R2: dev-org alone is exactly dev-org status, same code and output."""
    ran: list[str] = []

    def status(_args: argparse.Namespace) -> int:
        ran.append("status")
        result("2 need you")
        return Exit.OK

    monkeypatch.setitem(cli._HANDLER, "status", status)  # noqa: SLF001 - the dispatch table is the seam
    alone = cli.main([])
    alone_output = capsys.readouterr()
    typed = cli.main(["status"])
    typed_output = capsys.readouterr()
    assert alone == typed == 0
    assert alone_output == typed_output == ("2 need you\n", "")
    assert ran == ["status", "status"]


def test_no_command_and_status_agree_when_status_is_built(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI-R2 holds with the built overview too: both print the same view.

    The board, the log and the clock are held at the seams, so the two runs
    compare the same deterministic view: an empty board and a lost log read
    ``LOG DOWN: 0 need you`` and every block stands at its zero count.
    """
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", lambda: None)
    monkeypatch.setattr(status_module, "_now", lambda: datetime(2026, 12, 2, 9, 31, tzinfo=UTC))
    alone = cli.main([])
    alone_output = capsys.readouterr()
    typed = cli.main(["status"])
    typed_output = capsys.readouterr()
    assert alone == typed == Exit.UNREACHABLE
    assert alone_output == typed_output
    assert alone_output.out.startswith("LOG DOWN: at least 0 need you\n")
    assert "RUNNING 0 of 2" in alone_output.out
    assert "NEEDS YOU 0" in alone_output.out


def test_an_unknown_command_names_the_nearest(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-E13: statux is a wrong form (2), with status suggested.

    The spec's example typo, statsu, now lies nearer the stats command
    (issue #1449), so the test types one that only status is near.
    """
    assert cli.main(["statux"]) == Exit.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        'error: there is no command "statux"',
        '  why:  the nearest command is "status"',
        "  next: dev-org status",
    ]


def test_a_not_built_command_exits_five(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R32: a not-built command answers that it is not built, and exits five.

    ``init`` used to be the example; it now maps the repository, so the test
    drives the shell boundary with a handler that answers not-built, the same
    path ``main`` takes for a command with no built handler.
    """

    def handler(_args: object) -> int:
        name = "health"
        raise not_built(name)

    assert run(handler, None) == Exit.NOT_BUILT
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        'error: "health" is not built yet',
        "  why:  the specification names it; this generation does not have it",
        "  next: dev-org --help",
    ]


def test_the_json_codes_are_the_ones_the_page_names() -> None:
    """CLI-R6: every exit has its --json code, and the extra 1-codes exist."""
    assert {Code.USAGE, Code.UNREACHABLE, Code.NOT_ALLOWED, Code.NOT_BUILT} <= set(Code)
    assert {Code.FAILED, Code.WRONG_STATE, Code.NO_SUCH_ISSUE} <= set(Code)
    assert not_built("init").code == Code.NOT_BUILT
    assert usage("x").code == Code.USAGE
    assert unreachable("x").code == Code.UNREACHABLE
    assert not_allowed("x").code == Code.NOT_ALLOWED


def test_a_command_that_writes_nothing_is_quiet(capsys: pytest.CaptureFixture[str]) -> None:
    """A handler that returns 0 without a result prints nothing at all."""
    assert run(lambda _args: 0, None) == Exit.OK
    assert capsys.readouterr() == ("", "")


def test_ctrl_c_is_caught_at_the_shell_boundary_and_exits_130(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R42: an interrupting command stops at 130, quietly, never a traceback.

    The one boundary every long-running command crosses (follow --watch, log
    --follow) turns an operator's Ctrl-C into the shell's code 130 instead of
    letting KeyboardInterrupt unwind past the shell into a traceback.
    """

    def interrupted(_args: argparse.Namespace) -> int:
        result("watching…")
        raise KeyboardInterrupt  # as raised through a blocking wait by Ctrl-C

    assert run(interrupted, None) == cli_shell.SIGINT_CODE == 130
    # Quiet: no traceback, no error lines — the ^C the terminal echoed is enough.
    captured = capsys.readouterr()
    assert captured.out == "watching…\n"
    assert captured.err == ""


def test_a_json_error_is_one_object_on_stderr_with_the_same_exit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R35: with ``--json`` an error is one ``dev-org.error.v1`` on stderr."""
    error = usage('there is no command "statsu"', why=None, next_step="dev-org status")
    assert json_error(error) == Exit.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    obj = json.loads(captured.err)
    assert obj == {
        "schema": "dev-org.error.v1",
        "code": "usage",
        "exit": 2,
        "error": 'there is no command "statsu"',
        "why": None,
        "next": "dev-org status",
    }


# --------------------------------------------------------------------------
# The shared live waiting indicator (t-GH-532): one source of truth, never on
# a pipe, always carrying how long the wait took.
# --------------------------------------------------------------------------


class _SpinnerStream(io.StringIO):
    """A stderr double: a terminal or not, so the spinner can be tested."""

    def __init__(self, *, terminal: bool) -> None:
        super().__init__()
        self._terminal = terminal

    def isatty(self) -> bool:
        """Whether this stream is a terminal."""
        return self._terminal


class _SteppedClock:
    """A monotonic clock a test moves by hand; no real waiting happens."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        """Move the clock forward, as if time had passed."""
        self._now += seconds


def _spinner_cast(text: str) -> str:
    r"""The spinner bytes a terminal received, with \r framing removed."""
    text = text.replace("\r", "")
    # Drop the ANSI dim-cyan wraps so a colour test reads the plain line.
    return text.replace("\033[2;36m", "").replace("\033[0m", "")


def test_the_spinner_is_a_no_op_when_the_stream_is_not_a_terminal() -> None:
    """CLI-R5: a piped stream gets no frames, no colour, no timer, ever."""
    stream = _SpinnerStream(terminal=False)
    clock = _SteppedClock()
    done: list[str] = []
    with spinner("waiting for GH-403…", stream=stream, clock=clock, interval=0.0) as s:
        s.done()
        done.append(stream.getvalue())
    assert done == [""]  # not a single byte reached the pipe
    assert "\033" not in stream.getvalue()
    assert "\u2800" not in stream.getvalue()


def test_a_piped_or_piped_to_stream_never_draws_a_spinner() -> None:
    """One pipe stays byte-identical to a run with no spinner (the named rule)."""
    stream = _SpinnerStream(terminal=False)
    with spinner("waiting…", stream=stream, interval=0.0):
        pass
    assert stream.getvalue() == ""


def test_a_context_banner_draws_frames_and_a_live_timer_on_a_terminal() -> None:
    """A terminal sees braille motion and the elapsed seconds, not stillness."""
    stream = _SpinnerStream(terminal=True)
    clock = _SteppedClock()
    with spinner("waiting for GH-403", stream=stream, clock=clock, interval=0.0, threaded=False) as s:
        s.pulse()
        clock.advance(34)
        s.pulse()
        s.done()
    drawn = _spinner_cast(stream.getvalue())
    assert "⠋ waiting for GH-403… 0:00" in drawn
    assert "0:34" in drawn
    # The animation rewrites one line; not one newline reached the pipe.
    assert "\n" not in drawn
    # The braillle frames came from the shared set, not from the caller.
    assert any(frame in drawn for frame in ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"))


def test_a_finished_wait_journals_its_elapsed_time() -> None:
    """``done()`` prints ``… done in <elapsed>`` with the injected clock (rule)."""
    stream = _SpinnerStream(terminal=True)
    clock = _SteppedClock()
    with spinner("waiting for GH-403", stream=stream, clock=clock, interval=0.0) as s:
        clock.advance(34)
        s.done()
    assert "… waiting for GH-403 done in 34s" in _spinner_cast(stream.getvalue())


def test_the_done_line_carries_the_longer_elapsed_duration() -> None:
    """Nine minutes and fifty-eight seconds read ``9m 58s`` on the done line."""
    stream = _SpinnerStream(terminal=True)
    clock = _SteppedClock()
    with spinner("waiting", stream=stream, clock=clock, interval=0.0) as s:
        clock.advance(9 * 60 + 58)
        s.done()
    assert "… waiting done in 9m 58s" in _spinner_cast(stream.getvalue())


def test_done_is_idempotent_so_exit_and_explicit_done_print_once() -> None:
    """Calling ``done()`` and then leaving the block prints exactly one line."""
    stream = _SpinnerStream(terminal=True)
    clock = _SteppedClock()
    with spinner("waiting", stream=stream, clock=clock, interval=0.0) as s:
        clock.advance(5)
        s.done()
        s.done()
    assert _spinner_cast(stream.getvalue()).count("done in") == 1


def test_no_colour_suppresses_colour_but_keeps_the_frames() -> None:
    """``NO_COLOR`` stops the dim-cyan wrap, never the motion or the timer."""
    stream = _SpinnerStream(terminal=True)
    clock = _SteppedClock()
    with spinner(
        "waiting",
        stream=stream,
        environ={"NO_COLOR": "1"},
        clock=clock,
        interval=0.0,
        threaded=False,
    ) as s:
        s.pulse()
        s.done()
    raw = stream.getvalue()
    assert "\033" not in raw  # no escape code under NO_COLOR
    assert "⠋ waiting" in raw  # the frame still turns


def test_update_changes_the_message_the_spinner_shows() -> None:
    """``s.update(...)`` retitles the indicator, picked up on the next frame."""
    stream = _SpinnerStream(terminal=True)
    clock = _SteppedClock()
    with spinner("first", stream=stream, clock=clock, interval=0.0, threaded=False) as s:
        s.update("second phase")
        s.pulse()
        s.done()
    assert "⠋ second phase… 0:00" in _spinner_cast(stream.getvalue())


def test_without_an_injected_stream_the_spinner_uses_stderr() -> None:
    """The default is stderr, the progress stream, so the result stays clean."""
    assert spinner("waiting")._stream is sys.stderr  # noqa: SLF001 - the seam under test


def test_a_threaded_spinner_animates_while_the_wait_runs() -> None:
    """A background thread draws frames during a wait; done journals the time.

    The default production path: the caller's blocking wait just runs, the
    spinner ticks on its own, and ``done()`` (here via the ``with`` exit)
    records how long the wait took. A short real interval proves the thread
    actually animates without a long wait of its own.
    """
    stream = _SpinnerStream(terminal=True)
    with spinner("fetching the board", stream=stream, interval=0.01):
        time.sleep(0.05)
    text = stream.getvalue()
    assert any(frame in text for frame in ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"))
    assert "… fetching the board done in " in _spinner_cast(text)
