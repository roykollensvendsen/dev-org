"""No row of a tmux view wraps, at any width from 40 columns (TMUX-R10, issue #6005).

A wrapped row pushes the needs block off the pane's last row (TMUX-R14). The
views are drawn as text, so these tests draw the three kinds of window from
the reference story and measure every row, with no tmux server at all:

- the status window (window 0) shows ``dev-org status`` fitted to the pane;
- the loop window (window 1) shows the page of ``dev-org log``;
- a delivery window shows one delivery, here #13 at 09:31.
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest
from tests.test_cli_status import NOW, STORY, _attempt_of
from tests.test_tmux import READ_AT, _story13

from dev_org import cli
from dev_org.core.observe.log.log import LOG_DIR_ENV, FileLogStore
from dev_org.core.observe.log.log.tests.test_log import _story
from dev_org.core.observe.views.views import overview, windows
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import status as status_module
from dev_org.service.loop import loop_control

#: The widths the issue names: a phone, a split pane, a terminal, a wide one.
WIDTHS = (40, 60, 80, 120)

#: The pane height every window is drawn at; tall enough to hold each view.
HEIGHT = 40


@pytest.fixture
def story(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """The reference story held still: the board, the log and the clock."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: list(STORY))
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", _attempt_of)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    store = FileLogStore(tmp_path / "log")
    for record in _story():
        store.append(record)


def _printed(argv: list[str], width: int, monkeypatch: pytest.MonkeyPatch, capsys) -> list[str]:
    """What one command prints in a pane ``width`` columns wide."""
    monkeypatch.setenv("COLUMNS", str(width))
    capsys.readouterr()
    cli.main(argv)
    return capsys.readouterr().out.splitlines()


def _status_window(width: int, monkeypatch: pytest.MonkeyPatch, capsys) -> list[str]:
    """Window 0: ``dev-org status`` fitted to the pane as ``status --watch`` fits it."""
    lines = _printed(["status"], width, monkeypatch, capsys)
    return overview.render_overview(lines, height=HEIGHT, read_at=NOW, width=width)


def _loop_window(width: int, monkeypatch: pytest.MonkeyPatch, capsys) -> list[str]:
    """Window 1: the log page, as ``dev-org log --follow`` opens with it."""
    return _printed(["log"], width, monkeypatch, capsys)


def _delivery_window(width: int) -> list[str]:
    """The window of #13, running at 09:31 with a folded run of edits."""
    view = windows.DeliveryInput(records=_story13(), issue=13, width=width, height=HEIGHT, read_at=READ_AT)
    return windows.render_delivery_window(view)


def _too_wide(lines: list[str], width: int) -> list[str]:
    """The rows that would wrap in a pane ``width`` columns wide."""
    return [line for line in lines if cli_view.display_width(line) > width]


@pytest.mark.usefixtures("story")
@pytest.mark.parametrize("width", WIDTHS)
def test_no_row_of_any_window_is_wider_than_its_pane(
    width: int, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """The status, loop and delivery windows each fit ``width`` on every row."""
    drawn = {
        "status": _status_window(width, monkeypatch, capsys),
        "loop": _loop_window(width, monkeypatch, capsys),
        "delivery": _delivery_window(width),
    }
    for name, lines in drawn.items():
        assert any(line.strip() for line in lines), name
        assert _too_wide(lines, width) == [], name


@pytest.mark.usefixtures("story")
def test_drawing_every_window_starts_no_tmux(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """Every window is drawn as text: no ``tmux`` command runs while they are drawn."""
    calls: list[object] = []
    real = subprocess.Popen

    class Watched(real):  # type: ignore[misc, valid-type]
        def __init__(self, args, *rest, **kwargs) -> None:
            calls.append(args)
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Watched)
    for width in WIDTHS:
        _status_window(width, monkeypatch, capsys)
        _loop_window(width, monkeypatch, capsys)
        _delivery_window(width)
    assert [args for args in calls if "tmux" in str(args)] == []
