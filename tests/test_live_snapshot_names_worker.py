"""A live-folder change in a parallel run names the worker and every candidate test (issue #4905)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import _live_folders_guard as guard
import _running_tests
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

_OWN = "tests/test_a.py::test_own"
_OTHER = "tests/test_b.py::test_other"


def _one_change(state: Path) -> tuple[dict[str, guard.Stamp], dict[str, guard.Stamp]]:
    before = guard.snapshot((str(state),))
    (state / "written.json").write_text("{}", encoding="utf-8")
    return before, guard.snapshot((str(state),))


def test_a_change_names_the_file_the_worker_and_every_running_test(tmp_path: Path) -> None:
    shared = tmp_path / "running"
    _running_tests.mark("start", _OWN, 100, shared)
    _running_tests.mark("start", _OTHER, 150, shared)
    _running_tests.mark("end", "tests/test_c.py::test_done_before", 50, shared)
    candidates = tuple(_running_tests.running_between(_OWN, 100, 200, shared))
    state = tmp_path / "state"
    state.mkdir()
    before, after = _one_change(state)
    text = guard.message(_OWN, guard.changes(before, after), candidates)
    assert "written.json" in text
    assert f"seen by worker {_running_tests.WORKER}" in text
    assert _OWN in text
    assert _OTHER in text
    assert "test_done_before" not in text


def test_a_run_with_one_worker_gives_todays_message(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    before, after = _one_change(state)
    found = guard.changes(before, after)
    candidates = tuple(_running_tests.running_between(_OWN, 100, 200, tmp_path / "none"))
    assert candidates == (_OWN,)
    assert guard.message(_OWN, found, candidates) == (
        f"{_OWN} touched dev-org's real folders (DEL-R38, BOX-R7): "
        + "; ".join(found)
        + "; give the test folders of its own through dev_org.foundation.state.forms"
    )


def test_the_session_report_lists_each_change_with_its_candidate_tests(tmp_path: Path) -> None:
    live_state_writes.begin_session()
    assert "No file was created or changed" in live_state_writes.render()
    state = tmp_path / "state"
    state.mkdir()
    before, after = _one_change(state)
    guard.report_changes(_OWN, before, after, (_OTHER, _OWN))
    report = live_state_writes.render()
    live_state_writes.begin_session()
    assert "written.json" in report
    assert f"tests running on any worker: {_OTHER}, {_OWN}" in report
