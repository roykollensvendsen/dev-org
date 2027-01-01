"""A local check is not failed by the live loop's own log (issue #1402).

`dev-org check` runs its gates with a dev-org home of their own, so the
suite's log guard watches that home and not the live loop's log; the
guard itself still catches a test that writes the log it watches.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import _log_guard

from dev_org.core.observe.log.log import STORE_FILENAME
from dev_org.entries.commands.check import gate_environment
from dev_org.foundation.state import forms

#: What a gate's own process resolves: the log the guard watches, and the
#: config and state folders dev-org reads and writes.
_PLACES = (
    "import json; from dev_org.core.observe.log.log import operator_place; "
    "from dev_org.foundation.state import forms; "
    "print(json.dumps([str(operator_place()), str(forms.config_dir()), str(forms.state_dir())]))"
)


def _places_seen_by_gate(env: dict[str, str]) -> list[Path]:
    """The log, config and state folders a gate's own process resolves."""
    command = [sys.executable, "-c", _PLACES]
    done = subprocess.run(command, env=env, capture_output=True, text=True, check=True)
    return [Path(place) for place in json.loads(done.stdout)]


def _base(tmp_path: Path, **extra: str) -> dict[str, str]:
    """An operator's shell: a home folder and whatever else the test names."""
    return {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"), **extra}


def test_a_check_s_gates_watch_a_log_of_their_own(tmp_path: Path) -> None:
    """The live loop writing its log does not change what the guard watches."""
    live = tmp_path / "live-state"
    env = gate_environment(_base(tmp_path, DEVORG_STATE_DIR=str(live)), tmp_path / "check-home")
    watched_log, config, state = _places_seen_by_gate(env)
    for folder in (watched_log, config, state):
        assert folder.is_relative_to(tmp_path / "check-home"), folder
    before = _log_guard.snapshot(watched_log)
    live_log = forms.log_dir(live)
    live_log.mkdir(parents=True, exist_ok=True)
    (live_log / STORE_FILENAME).write_text('{"by": "the live loop"}\n', encoding="utf-8")
    assert _log_guard.changed(watched_log, before) == []


def test_a_check_s_gates_never_start_a_real_engine(tmp_path: Path) -> None:
    """The real-engine opt-in of the operator's shell does not reach a gate."""
    env = gate_environment(_base(tmp_path, DEVORG_REAL_ENGINES="1"), tmp_path / "check-home")
    assert "DEVORG_REAL_ENGINES" not in env


def test_the_guard_still_fails_when_a_test_writes_the_log_it_watches(tmp_path: Path) -> None:
    """A test that appends to, or creates, the watched log is named by the guard."""
    (tmp_path / STORE_FILENAME).write_text("one\n", encoding="utf-8")
    before = _log_guard.snapshot(tmp_path)
    assert _log_guard.changed(tmp_path, before) == []
    with (tmp_path / STORE_FILENAME).open("a", encoding="utf-8") as store:
        store.write("two\n")
    assert _log_guard.changed(tmp_path, before) == [STORE_FILENAME]
    empty = tmp_path / "empty"
    empty.mkdir()
    nothing = _log_guard.snapshot(empty)
    (empty / STORE_FILENAME).write_text("new\n", encoding="utf-8")
    assert _log_guard.changed(empty, nothing) == [STORE_FILENAME]


def test_two_checks_at_once_watch_separate_logs(tmp_path: Path) -> None:
    """Two checks side by side never share a home, so neither sees the other."""
    base = _base(tmp_path)
    first_log = _places_seen_by_gate(gate_environment(base, tmp_path / "first"))[0]
    second_log = _places_seen_by_gate(gate_environment(base, tmp_path / "second"))[0]
    assert first_log != second_log
    before = _log_guard.snapshot(second_log)
    first_log.mkdir(parents=True, exist_ok=True)
    (first_log / STORE_FILENAME).write_text('{"by": "the first check"}\n', encoding="utf-8")
    assert _log_guard.changed(second_log, before) == []
    for log in (first_log, second_log):
        assert not log.is_relative_to(tmp_path / "home")
