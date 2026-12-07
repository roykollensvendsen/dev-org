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

from typing import TYPE_CHECKING

import pytest

from dev_org import cli, cli_shell
from dev_org.cli_shell import (
    CliError,
    Code,
    Exit,
    checked,
    hint,
    issue_arg,
    not_allowed,
    not_built,
    progress,
    render_error,
    result,
    run,
    text_arg,
    unreachable,
    usage,
    warning,
)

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


def test_no_command_and_status_agree_while_status_is_not_built(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R2 holds before the overview exists too: both say the same."""
    alone = cli.main([])
    alone_output = capsys.readouterr()
    typed = cli.main(["status"])
    typed_output = capsys.readouterr()
    assert alone == typed == Exit.NOT_BUILT
    assert alone_output == typed_output
    assert alone_output.err.startswith('error: "status" is not built yet\n')


def test_an_unknown_command_names_the_nearest(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-E13: statsu is a wrong form (2), with status suggested."""
    assert cli.main(["statsu"]) == Exit.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        'error: there is no command "statsu"',
        '  why:  the nearest command is "status"',
        "  next: dev-org status",
    ]


def test_a_not_built_command_exits_five(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R32: the specification names it, this generation lacks it."""
    assert cli.main(["init"]) == Exit.NOT_BUILT
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        'error: "init" is not built yet',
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


def test_deliver_takes_the_issue_as_its_first_word(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R1: `deliver 17` and `deliver '#17'` are the positional form."""
    assert cli.main(["deliver", "17", "--dry-run"]) == Exit.OK
    assert "GH-17" in capsys.readouterr().out
    assert cli.main(["deliver", "#17", "--dry-run"]) == Exit.OK
    assert "GH-17" in capsys.readouterr().out


def test_deliver_without_an_issue_is_typed_wrongly(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R1 and CLI-R7: no issue after the command is exit 2 in three lines."""
    assert cli.main(["deliver"]) == Exit.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines()[:2] == [
        "error: deliver needs an issue number",
        '  why:  nothing came after "deliver"',
    ]


def test_deliver_given_two_different_issues_is_typed_wrongly(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R1: the positional issue and --issue may not disagree."""
    assert cli.main(["deliver", "13", "--issue", "14", "--dry-run"]) == Exit.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "two different issues" in captured.err


def test_steer_takes_issue_then_every_word_as_the_text(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R1: steer 13 keep going --dry-run joins the words, then sees the option."""
    # No session is recorded for the task, and no log can be read either way:
    # the grammar itself is what is pinned here, by the refusal it reaches.
    assert cli.main(["steer", "13"]) == Exit.USAGE  # no words: empty text
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "needs words" in captured.err
    assert cli.main(["steer", "13", "<your words>"]) == Exit.USAGE
    assert "placeholder" in capsys.readouterr().err


def test_session_takes_the_issue_as_its_first_word(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI-R1 and CLI-R8: session 13 looks t-GH-13 up; nothing recorded is exit 0."""
    monkeypatch.setattr(cli, "_durable_events", list)
    assert cli.main(["session", "13"]) == Exit.OK
    captured = capsys.readouterr()
    assert "no engine session recorded for task t-GH-13." in captured.out
    assert captured.err == ""


def test_follow_lookback_tells_unreadable_from_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI-R8: follow 13 with the log down is exit 3, not an empty page."""
    monkeypatch.setattr(cli, "_durable_store", lambda **_kw: None)
    assert cli.main(["follow", "13"]) == Exit.UNREACHABLE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: the log cannot be read\n")


def test_a_foreign_option_is_typed_wrongly_in_the_shells_shape(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R7 and CLI-R30: another command's option is refused in three lines."""
    assert cli.main(["tmux", "--issue", "5"]) == Exit.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert lines[0].startswith("error: ")
    assert len(lines) <= 3


def test_an_uppercase_command_is_typed_wrongly(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R1: one lower-case word; `Status` names its nearest, `status`."""
    assert cli.main(["Status"]) == Exit.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert 'there is no command "Status"' in captured.err


def test_a_command_that_writes_nothing_is_quiet(capsys: pytest.CaptureFixture[str]) -> None:
    """A handler that returns 0 without a result prints nothing at all."""
    assert run(lambda _args: 0, None) == Exit.OK
    assert capsys.readouterr() == ("", "")
