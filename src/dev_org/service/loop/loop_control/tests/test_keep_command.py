"""``dev-org keep`` runs the keeper from the command line (DEL-R16, DEL-R17, issue #6756).

These tests go through the real command-line entry with the keeper's real
parts: the lock and the stop marker are real files in a state folder of the
test's own. Only the process start is recorded instead of made, so no real
loop is started.
"""

from __future__ import annotations

import subprocess
import sys
import types
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.board.loop import loop_lock
from dev_org.entries.cli import completion, durable_store
from dev_org.entries.cli.command_options import COMMAND_OPTIONS
from dev_org.entries.cli.completion import COMMAND_HELP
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


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The command lines the keeper starts, recorded instead of run."""
    calls: list[list[str]] = []

    def record(argv: list[str], **_kwargs: object) -> object:
        calls.append(list(argv))
        return object()

    fake = types.SimpleNamespace(Popen=record, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT)
    monkeypatch.setattr(keeper, "subprocess", fake)
    return calls


def test_keep_once_starts_one_lost_loop(state: pathlib.Path, started: list[list[str]]) -> None:
    """A lock naming a gone process and no stop marker: ``keep --once`` starts one loop and exits 0."""
    loop_lock.write("1.0.0", root=state, pid=_dead_pid())
    assert cli.main(["keep", "--once"]) == 0
    assert started == [[sys.executable, "-m", "dev_org.cli", "work", "--loop"]]


def test_keep_once_with_a_stop_marker_starts_none(state: pathlib.Path, started: list[list[str]]) -> None:
    """A stop marker holds the keeper back even when the locked process is gone."""
    loop_lock.write("1.0.0", root=state, pid=_dead_pid())
    forms.loop_stop_path(state).write_text('{"by": "dev-org stop"}\n', encoding="utf-8")
    assert cli.main(["keep", "--once"]) == 0
    assert started == []


@pytest.mark.usefixtures("state")
def test_keep_once_without_a_lock_starts_none(started: list[list[str]]) -> None:
    """A loop that ended cleanly removed its lock, so nothing is started."""
    assert cli.main(["keep", "--once"]) == 0
    assert started == []


@pytest.mark.usefixtures("state")
def test_keep_runs_the_keeper_until_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ``--once`` the command hands the installed parts to the endless keeper."""
    kept: list[keeper.KeeperParts] = []

    def record(parts: keeper.KeeperParts, **kwargs: object) -> int:
        assert kwargs == {}
        kept.append(parts)
        return 0

    monkeypatch.setattr(keeper, "keep", record)
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: object())
    assert cli.main(["keep"]) == 0
    assert [p.start for p in kept] == [keeper.start_loop_process]


@pytest.mark.usefixtures("state")
def test_keep_refuses_at_once_when_the_log_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A loop cannot run without its log, so the endless keeper ends with exit 3, not never (CLI-R4)."""
    kept: list[keeper.KeeperParts] = []
    monkeypatch.setattr(keeper, "keep", lambda parts, **_kwargs: kept.append(parts) or 0)
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: None)
    assert cli.main(["keep"]) == 3
    assert kept == []
    assert "the log cannot be read" in capsys.readouterr().err


def test_keep_is_in_the_table_help_and_completion(capsys: pytest.CaptureFixture[str]) -> None:
    """``keep`` and its ``--once`` are in the option table, the help and both completion scripts."""
    assert [o.flags for o in COMMAND_OPTIONS["keep"]] == [("--once",)]
    assert "keep" in COMMAND_HELP
    assert "    keep)" in completion.bash_script()
    assert "    keep)" in completion.zsh_script()
    with pytest.raises(SystemExit) as shown:
        cli.main(["keep", "--help"])
    assert shown.value.code == 0
    assert "--once" in capsys.readouterr().out


@pytest.mark.usefixtures("state")
def test_the_started_loop_writes_to_the_log_folder(started: list[list[str]]) -> None:
    """The real start opens the keeper's log in the log folder and starts ``work --loop``."""
    keeper.start_loop_process()
    assert (forms.log_dir() / "keeper-loop.log").exists()
    assert started[-1][-2:] == ["work", "--loop"]
