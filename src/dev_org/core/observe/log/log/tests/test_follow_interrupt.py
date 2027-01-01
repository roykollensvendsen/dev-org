"""Ctrl-C ends ``dev-org log --follow`` with 130, or with 3 while the log is down.

LOG-R19 and CLI-R42: a view that keeps reading ends at once and quietly
on Ctrl-C, with the shell's code 130, so a script can tell an interrupted
follow from one that finished. While the log cannot be read it ends with 3.
Each run goes through the command line on a test log of its own (LOG-R9).
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import LOG_DIR_ENV, FileLogStore, make_record
from dev_org.entries.cli.cli_shell import SIGINT_CODE, Exit
from dev_org.entries.commands.log import log_follow
from dev_org.foundation.state import forms


def _isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FileLogStore:
    """A test log of its own holding one picked event."""
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "test-log"))
    store = FileLogStore(tmp_path / "test-log")
    store.append(
        make_record(
            "delivery.picked",
            "example/shop",
            {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"},
            issue=11,
            occurred_at="2026-12-02T08:10:00Z",
            text="The cart total includes shipping",
        )
    )
    return store


def _ctrl_c_at_second_wait(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, before: object = None
) -> list[str]:
    """Press Ctrl-C at the second wait; return what stdout held at that moment.

    ``before`` is called at the first wait, so a test can break the log there.
    """
    seen: list[str] = []
    waits = [0]

    def wait(_seconds: float) -> None:
        waits[0] += 1
        if waits[0] == 1 and callable(before):
            before()
        if waits[0] == 2:
            seen.append(capsys.readouterr().out)
            raise KeyboardInterrupt

    monkeypatch.setattr(log_follow, "time", types.SimpleNamespace(sleep=wait))
    return seen


@pytest.mark.parametrize("terminal", [True, False])
def test_ctrl_c_ends_a_follow_with_130_quietly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, terminal: bool
) -> None:
    """Ctrl-C ends the follow with 130, no traceback, and nothing more on stdout."""
    _isolated_store(tmp_path, monkeypatch)
    monkeypatch.setattr(log_follow, "is_terminal", lambda: terminal)
    seen = _ctrl_c_at_second_wait(monkeypatch, capsys)
    assert cli.main(["log", "--follow"]) == SIGINT_CODE == 130
    captured = capsys.readouterr()
    assert "The cart total includes shipping" in seen[0]
    assert captured.out == ""
    assert "Traceback" not in captured.err
    assert "KeyboardInterrupt" not in captured.err


def test_ctrl_c_ends_a_json_follow_with_130_quietly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The JSON stream ends the same way: 130, and nothing more on stdout."""
    _isolated_store(tmp_path, monkeypatch)
    seen = _ctrl_c_at_second_wait(monkeypatch, capsys)
    assert cli.main(["log", "--follow", "--json"]) == SIGINT_CODE
    captured = capsys.readouterr()
    assert '"delivery.picked"' in seen[0]
    assert captured.out == ""
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_ctrl_c_while_the_log_cannot_be_read_ends_with_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    """Ctrl-C while the log store cannot be read ends the follow with 3 (LOG-R19)."""
    store = _isolated_store(tmp_path, monkeypatch)

    def break_the_log() -> None:
        store.store_path.write_text("bad{{\n", encoding="utf-8")

    _ctrl_c_at_second_wait(monkeypatch, capsys, before=break_the_log)
    assert cli.main(["log", "--follow", *extra]) == int(Exit.UNREACHABLE) == 3
    assert "Traceback" not in capsys.readouterr().err


def test_the_log_page_no_longer_says_ctrl_c_ends_a_follow_with_0() -> None:
    """The rule LOG-R19 and its status lines say 130 and 3, never 0."""
    page = Path(__file__).resolve().parents[7] / "spec" / "surfaces" / "log.md"
    lines = page.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("**LOG-R19**"))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("**LOG-R"))
    rule = "\n".join(lines[start:end])
    assert "Ctrl-C ends with exit code 130" in rule
    assert "exit code 0" not in rule
