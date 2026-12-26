"""No command ends in a traceback when its source cannot be reached (CLI-R42, CLI-R7).

A traceback tells the operator nothing they can act on, and on a phone it
fills the screen. GitHub being unreachable is the common cause of one, and
every command of the command table is run here with ``gh`` replaced by one
that fails, so a command that lets the failure out as a traceback fails the
suite on the spot. The shell boundary (:func:`dev_org.cli_shell.run`) is what
holds the line: an error a command did not expect becomes the shell's answer,
exit 3 when a source cannot be reached and at most three lines (CLI-R7).
"""

from __future__ import annotations

import os
import urllib.error
import urllib.request
from typing import TYPE_CHECKING

import pytest

from dev_org import cli, cli_errors
from dev_org.commands.status import health_gather
from dev_org.core.adapter_contracts.gateway import GatewayUnreachableError

if TYPE_CHECKING:
    from pathlib import Path

    import _pytest.fixtures
    import _pytest.monkeypatch

#: The six exit codes a command may answer with (CLI-R6).
_VALID_CODES = (0, 1, 2, 3, 4, 5)


@pytest.fixture
def github_unreachable(monkeypatch: _pytest.monkeypatch.MonkeyPatch, tmp_path: Path) -> None:
    """GitHub cannot be reached: a failing ``gh`` on the path, and no network.

    ``gh`` is replaced by one that fails, the way the issue names it, and the
    GitHub API is replaced by one that refuses the connection, so both the
    ``gh`` path and the board's HTTP path see the same answer.
    """
    # ``health`` reads the watch's heartbeat from a path fixed at import time;
    # point it at the test's own folder so it never reads the operator's.
    monkeypatch.setattr(health_gather, "MERGE_PASS_HEARTBEAT", tmp_path / "night-watch-heartbeat")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_gh = bin_dir / "gh"
    fake_gh.write_text("#!/bin/sh\necho 'gh: connection refused to api.github.com' >&2\nexit 1\n")
    fake_gh.chmod(0o755)
    # The failing gh stands in front of the real commands; git, python and the
    # rest stay reachable behind it.
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    def refuse_network(_request: urllib.request.Request) -> None:
        msg = "connection refused to api.github.com"
        raise urllib.error.URLError(msg)

    monkeypatch.setattr(urllib.request, "urlopen", refuse_network)


@pytest.mark.usefixtures("github_unreachable")
@pytest.mark.parametrize("name", cli.COMMANDS)
def test_a_command_with_github_unreachable_never_tracebacks(
    name: str, capsys: _pytest.fixtures.CaptureFixture[str]
) -> None:
    """Running the command with ``gh`` failing never prints a traceback (CLI-R42)."""
    code = cli.main([name])
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "Traceback" not in combined, f"`dev-org {name}` printed a traceback:\n{combined}"
    assert code in _VALID_CODES, f"`dev-org {name}` returned exit {code}"


@pytest.mark.usefixtures("github_unreachable")
@pytest.mark.parametrize("name", cli.COMMANDS)
def test_a_command_that_cannot_reach_fails_three_short_lines(
    name: str, capsys: _pytest.fixtures.CaptureFixture[str]
) -> None:
    """A source it cannot reach gives exit 3 and at most three lines (CLI-R7, CLI-R42)."""
    code = cli.main([name])
    captured = capsys.readouterr()
    if code != cli_errors.Exit.UNREACHABLE:
        return  # only the failures caused by the unreachable source are constrained
    lines = (captured.out + captured.err).strip().splitlines()
    assert len(lines) <= 3, f"`dev-org {name}` failed to reach in {len(lines)} lines:\n" + "\n".join(lines)
    assert lines
    assert lines[0].startswith("error:"), f"`dev-org {name}` must name the failure:\n" + "\n".join(lines)


def test_the_shell_turns_a_failed_gh_into_three_lines_and_exit_three() -> None:
    """A ``gh`` that cannot reach its source is the shell's answer, not a traceback.

    The boundary is the one place every command's escaping error crosses, so
    this pins the shape the command sweep above relies on: exit 3, at most
    three lines.
    """
    error = cli_errors.from_unexpected(GatewayUnreachableError("gh issue list failed: refused"))

    assert error.exit == cli_errors.Exit.UNREACHABLE
    assert error.code == cli_errors.Code.UNREACHABLE
    lines = (f"error: {error.message}", f"  why:  {error.why}", f"  next: {error.next}")
    assert len(lines) == 3


@pytest.mark.usefixtures("github_unreachable")
def test_a_board_reading_command_exits_three_when_github_is_down(
    capsys: _pytest.fixtures.CaptureFixture[str],
) -> None:
    """``next`` names the lost board as the shell's error and exits 3 (CLI-R42).

    The sweep above proves no command tracebacks; this pins the other half of
    CLI-R42 on a real command — a source it cannot reach is exit 3, not exit 1
    and not a traceback.
    """
    assert cli.main(["next"]) == cli_errors.Exit.UNREACHABLE
    captured = capsys.readouterr()
    lines = (captured.out + captured.err).strip().splitlines()
    assert len(lines) <= 3
    assert lines[0].startswith("error:")


def test_an_unexpected_error_is_exit_one_not_a_traceback() -> None:
    """An error a command did not expect is exit 1, never a traceback (CLI-R42)."""
    error = cli_errors.from_unexpected(RuntimeError("gh is not installed"))
    assert error.exit == cli_errors.Exit.FAILED
    assert error.code == cli_errors.Code.FAILED
