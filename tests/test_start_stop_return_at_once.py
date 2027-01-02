"""``dev-org start`` and ``dev-org stop`` return at once and say the state that now holds (CLI-R26).

A stop never waits for a running attempt to end (DEL-R19): each test runs the
command itself, through the same entry the shell uses, while a scripted child
process plays the engine of an attempt in flight. The child and every folder
the commands read or write belong to the test, so no real engine starts and
no live state is touched (DEL-R38).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.foundation.state import forms
from dev_org.model.machines import hub_checks
from dev_org.service.delivery import attempt_records
from dev_org.service.hosts import hub_facts
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

#: How long either command may take, by the issue's acceptance criteria.
AT_ONCE_S = 5.0

#: A hub with everything the loop needs, so ``start`` is not refused for the test's empty config.
_WHOLE_HUB = hub_checks.HubFacts(
    git_installed=True,
    app_id_set=True,
    pem_present=True,
    keys_file="/cfg/keys.env",
    pem_file="/cfg/dev-org-app.pem",
    model="",
    key_name=None,
    key_reason=None,
    checks_command="",
    settings_file="/cfg/config.toml",
)

#: The scripted engine: it only waits, far longer than either command may take.
_SCRIPTED_ENGINE = "import time; time.sleep(120)"


@pytest.fixture
def own_folders(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """Fresh dev-org folders in ``tmp_path``, and a hub the loop could work on."""
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    monkeypatch.delenv(forms.CONFIG_DIR_ENV, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("DEVORG_BOARD_DIR", str(tmp_path / "board"))
    monkeypatch.setattr(loop_control, "STOP_MARKER", forms.loop_stop_path())
    monkeypatch.setattr(hub_facts, "read", lambda: _WHOLE_HUB)
    return tmp_path


@pytest.fixture
def running_attempt(own_folders: pathlib.Path) -> Iterator[subprocess.Popen[bytes]]:
    """Attempt 1 on issue 21, in its engine step, with a scripted child holding its claim."""
    del own_folders
    engine = subprocess.Popen([sys.executable, "-c", _SCRIPTED_ENGINE])
    try:
        attempt_claim.take(forms.claims_dir(), external_id="GH-21", attempt_id="a-21", pid=engine.pid)
        running = {"attempt": 1, "phase": "engine", "branch": "devorg/21-scripted"}
        attempt_records.save_attempts(forms.state_dir(), {"21": running})
        yield engine
    finally:
        engine.kill()
        engine.wait()


def _timed(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, float, list[str]]:
    """Run one dev-org command: its exit code, the seconds it took, and the lines it printed."""
    capsys.readouterr()
    began = time.monotonic()
    code = cli.main(argv)
    took = time.monotonic() - began
    return code, took, capsys.readouterr().out.splitlines()


def _stored_state() -> str:
    """The loop's run state as the commands stored it."""
    return str(json.loads((forms.state_dir() / "loop-state.json").read_text(encoding="utf-8"))["state"])


def test_stop_returns_at_once_while_a_scripted_attempt_runs_and_says_the_loop_is_stopped(
    running_attempt: subprocess.Popen[bytes], capsys: pytest.CaptureFixture[str]
) -> None:
    code, took, lines = _timed(["stop"], capsys)
    assert code == 0
    assert took < AT_ONCE_S
    assert lines[0] == "dev-org stop: the loop is stopped; nothing new starts and nothing merges"
    assert _stored_state() == "stopped"
    assert running_attempt.poll() is None, "the stop ended the running attempt instead of letting it run on"
    stored = attempt_records.load_attempts(forms.state_dir())["21"]
    assert attempt_records.is_running(stored)


def test_start_returns_at_once_and_says_the_loop_now_runs(
    running_attempt: subprocess.Popen[bytes], capsys: pytest.CaptureFixture[str]
) -> None:
    del running_attempt
    assert _timed(["stop"], capsys)[0] == 0
    code, took, lines = _timed(["start"], capsys)
    assert code == 0
    assert took < AT_ONCE_S
    assert lines[-1] == "dev-org start: the loop is running"
    assert _stored_state() == "running"


def test_start_on_a_running_loop_says_so_at_once_and_exits_zero(
    own_folders: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    del own_folders
    assert _timed(["start"], capsys)[0] == 0
    code, took, lines = _timed(["start"], capsys)
    assert code == 0
    assert took < AT_ONCE_S
    assert lines[-1].startswith("dev-org start: the loop is already running since ")
    assert lines[-1].endswith("; nothing was started")
    assert _stored_state() == "running"


def test_start_and_stop_start_no_engine_and_write_only_the_tests_own_folders(
    running_attempt: subprocess.Popen[bytes],
    own_folders: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del running_attempt
    started: list[object] = []

    def no_child(*args: object, **_kwargs: object) -> None:
        started.append(args)
        pytest.fail(f"start or stop started a process: {args!r}")

    monkeypatch.setattr(subprocess, "Popen", no_child)
    for argv in (["stop"], ["start"], ["stop"]):
        assert _timed(argv, capsys)[0] == 0
    assert started == []
    assert forms.state_dir().is_relative_to(own_folders)
    assert forms.loop_stop_path().is_relative_to(own_folders)
    assert (forms.state_dir() / "loop-state.json").is_file()
