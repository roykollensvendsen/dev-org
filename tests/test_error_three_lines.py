"""Every refusal the shared command error gives fits three lines of 80 columns (issue #5870).

CLI-R7 keeps an error to at most three lines, so it reads at a glance on a
phone, and CLI-R14 keeps every line within 80 columns. Each refusal
:mod:`dev_org.service.loop.cli_errors` can build is printed here the way the shell prints
it, with the longest arguments its real callers pass, and measured on stderr.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.error import URLError

import pytest

from dev_org.entries.cli import cli_shell
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.service.loop.cli_errors import CliError

MAX_LINES = 3
MAX_WIDTH = 80
TASK = "t-GH-5870"


def _session_identity_refusal() -> CliError:
    """The refusal ``dev-org session --task`` gives a caller it cannot prove."""
    return cli_errors.read_refused(
        f"the transcript of {TASK}",
        level="identity",
        reason="role operator refused, identity is not verified",
        allow="on the hub, run it as role operator with a proven --actor",
    )


def _session_scope_refusal() -> CliError:
    """The refusal ``dev-org session --task`` gives a role outside the task's project."""
    return cli_errors.read_refused(
        f"the transcript of {TASK}",
        level="project scope",
        reason="role operator in p-1 does not cover this task",
        allow="use role observer or operator, with the task's own --org and --project",
    )


REFUSALS: dict[str, Callable[[], CliError]] = {
    "usage": lambda: cli_errors.usage("--issue needs a number", next_step="dev-org work --help"),
    "failed": lambda: cli_errors.failed("the merge failed", why="checks are red", next_step="dev-org flow"),
    "wrong_state": lambda: cli_errors.wrong_state(
        f"{TASK} is already merged", next_step=f"dev-org show {TASK}"
    ),
    "no_such_issue": lambda: cli_errors.no_such_issue(
        "issue #99999 does not exist", next_step="dev-org backlog"
    ),
    "unreachable": lambda: cli_errors.unreachable("GitHub cannot be reached", next_step="dev-org doctor"),
    "not_allowed": lambda: cli_errors.not_allowed("you may not merge here", next_step="dev-org roles"),
    "read_refused identity": _session_identity_refusal,
    "read_refused project scope": _session_scope_refusal,
    "engine_refused": lambda: cli_errors.engine_refused(
        "merge", "t-GH-5870-a1", again="dev-org merge 5870", mark=ATTEMPT_ENV
    ),
    "not_built": lambda: cli_errors.not_built("deploy"),
    "from_os_error tool missing": lambda: cli_errors.from_os_error(
        FileNotFoundError(2, "No such file or directory", "gh")
    ),
    "from_os_error connection": lambda: cli_errors.from_os_error(
        ConnectionRefusedError(111, "Connection refused")
    ),
    "from_os_error url": lambda: cli_errors.from_os_error(URLError("timed out")),
    "from_os_error other": lambda: cli_errors.from_os_error(PermissionError(13, "Permission denied")),
    "log_unreadable": cli_errors.log_unreadable,
}


def _printed(make: Callable[[], CliError], capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines the shell prints on stderr for the refusal ``make`` builds."""
    cli_shell.render_error(make())
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err.splitlines()


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_every_refusal_prints_at_most_three_lines(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    """A refusal over three lines on stderr fails, naming it and its count (CLI-R7)."""
    lines = _printed(REFUSALS[name], capsys)
    assert len(lines) <= MAX_LINES, f"{name} printed {len(lines)} lines: {lines}"


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_no_refusal_line_is_wider_than_80_columns(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    """A refusal line over 80 columns fails, naming the refusal and the line (CLI-R14)."""
    wide = [line for line in _printed(REFUSALS[name], capsys) if len(line) > MAX_WIDTH]
    assert not wide, f"{name} printed {len(wide)} lines wider than {MAX_WIDTH} columns: {wide}"


def test_the_list_covers_every_refusal_the_module_builds() -> None:
    """A new refusal in the shared module must be added to the list above."""
    builders = {
        name
        for name, value in vars(cli_errors).items()
        if callable(value) and getattr(value, "__module__", "") == cli_errors.__name__ and name.islower()
    }
    covered = {name.split()[0] for name in REFUSALS}
    assert builders <= covered, f"refusals not measured: {sorted(builders - covered)}"
