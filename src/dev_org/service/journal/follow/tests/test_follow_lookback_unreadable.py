"""A backward look with the log down is the error of CLI-R18, never an empty history (issue #5579).

``dev-org follow --task`` and ``--since``/``--until`` read the log through the
log command; the older look into the durable log, ``service._follow_lookback``,
reports a missing store the same way. A log that was read and holds nothing
still says so on stdout and exits 0.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.foundation.state.forms import LOG_DIR_ENV
from dev_org.service.journal.follow import watch
from dev_org.service.loop import cli_errors, service

if TYPE_CHECKING:
    from pathlib import Path

ERROR = [
    "error: the log cannot be read",
    "  why:  the log store holds a line that cannot be read",
    "  next: dev-org doctor",
]


def _unreadable_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the log at a store whose one line cannot be read."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    (tmp_path / "events.jsonl").write_text("bad{{\n", encoding="utf-8")


def _error_lines(err: str) -> list[str]:
    """The error's own lines, without the old-name warning of CLI-R33."""
    return [line for line in err.splitlines() if not line.startswith("warning:")]


def test_follow_task_with_the_log_down_prints_only_the_error_and_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``follow --task`` with an unreadable log gives the three error lines and exit 3."""
    _unreadable_log(tmp_path, monkeypatch)
    assert cli.main(["follow", "--task", "t-GH-94"]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert _error_lines(captured.err) == ERROR
    assert "nothing to show" not in captured.err
    assert "degraded:" not in captured.err


@pytest.mark.parametrize(
    "window",
    [["--since", "2026-12-01"], ["--since", "2026-12-01", "--until", "2026-12-02"]],
    ids=["since", "since-until"],
)
def test_follow_since_with_the_log_down_prints_only_the_error_and_exits_three(
    window: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``follow --since`` (with or without ``--until``) gives the same error and exit 3."""
    _unreadable_log(tmp_path, monkeypatch)
    assert cli.main(["follow", *window]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert _error_lines(captured.err) == ERROR


def test_follow_task_on_a_readable_empty_log_says_nothing_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log that was read and holds nothing for the task is no error: a plain line, exit 0."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    assert cli.main(["follow", "--task", "t-GH-94"]) == 0
    captured = capsys.readouterr()
    assert "no events for #94 yet" in captured.out
    assert "error:" not in captured.err


def test_the_lookback_helper_without_a_store_raises_the_log_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The service's backward look turns a missing store into the error of exit code 3."""
    monkeypatch.setattr(service, "_durable_store", lambda **_: None)
    look = vars(service)["_follow_lookback"]
    for task, since in (("t-GH-94", None), (None, "2026-12-01T00:00:00Z")):
        with pytest.raises(cli_errors.CliError) as caught:
            look(task=task, since=since, until=None)
        assert caught.value.exit == cli_errors.log_unreadable().exit == 3
    assert capsys.readouterr().out == ""


def test_the_follow_module_reports_a_missing_store_to_its_caller(capsys: pytest.CaptureFixture[str]) -> None:
    """The follow module prints nothing without a store and says so to its caller."""
    with pytest.raises(watch.LookbackLogUnreadableError):
        watch.follow_lookback(None, task="t-GH-94", since=None, until=None)
    assert capsys.readouterr().out == ""
