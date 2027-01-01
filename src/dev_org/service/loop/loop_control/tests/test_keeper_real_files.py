"""The keeper's own parts read the real lock and stop marker (DEL-R17, issue #6582).

The other keeper tests replace every part; these keep the defaults and only
point the state folder at a temporary one, so the real files decide.
"""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop import loop_lock
from dev_org.foundation.state import forms
from dev_org.service.loop.loop_control import keeper

if TYPE_CHECKING:
    import pathlib


@pytest.fixture
def state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A state folder of the test's own, which the keeper's defaults read."""
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(tmp_path))
    return tmp_path


def _dead_pid() -> int:
    """The process id of a child that has already ended."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _starts() -> tuple[list[int], keeper.KeeperParts]:
    """Default parts with a fake start that counts its calls."""
    starts: list[int] = []
    return starts, keeper.KeeperParts(start=lambda: starts.append(1), sleep=lambda _s: None)


def test_a_dead_lock_on_disk_is_started(state: pathlib.Path) -> None:
    """A lock file naming an ended process, with no marker, makes the keeper start the loop."""
    loop_lock.write("1.0.0", root=state, pid=_dead_pid())
    starts, parts = _starts()
    assert keeper.keep_once(parts)
    assert starts == [1]


def test_a_stop_marker_on_disk_starts_nothing(state: pathlib.Path) -> None:
    """The real ``loop-stop`` marker holds the keeper back even when the locked process is gone."""
    loop_lock.write("1.0.0", root=state, pid=_dead_pid())
    forms.loop_stop_path(state).write_text('{"by": "dev-org stop"}\n', encoding="utf-8")
    starts, parts = _starts()
    assert not keeper.keep_once(parts)
    assert starts == []


def test_a_live_lock_on_disk_starts_nothing(state: pathlib.Path) -> None:
    """A lock naming this running process is live, so the keeper starts nothing."""
    loop_lock.write("1.0.0", root=state)
    starts, parts = _starts()
    assert not keeper.keep_once(parts)
    assert starts == []
