"""After each merge to main the newest commit is measured once, in the background (issue #1791)."""

from __future__ import annotations

import fcntl
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.quality.quality import ci_coverage
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.cli import quality_refresh
from dev_org.entries.commands.merge.merge_step_wiring import QUALITY_HISTORY
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _no_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test asks GitHub for CI's coverage figures."""
    monkeypatch.setattr(quality_refresh, "ci_figures", lambda _w, _c: None)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _shared_checkout(tmp_path: Path) -> tuple[Path, str]:
    """A bare origin with one commit on main, and a clone of it as the shared checkout."""
    seed = tmp_path / "seed"
    (seed / "src" / "dev_org").mkdir(parents=True)
    (seed / "src" / "dev_org" / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q", "-b", "main", str(seed))
    _git(seed, "add", ".")
    _git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
    _git(tmp_path, "clone", "-q", "--bare", str(seed), str(tmp_path / "origin.git"))
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(tmp_path / "shared"))
    return tmp_path / "shared", _git(seed, "rev-parse", "HEAD")


def _doc(commit: str) -> dict[str, object]:
    return {
        "schema": quality.SCHEMA,
        "commit": commit,
        "measured_at": "2026-12-24T10:00:00+00:00",
        "profile": "dev-org",
        "layers": [],
        "system": {},
        "modules": [],
    }


class _Child:
    def __init__(self) -> None:
        self.alive = True

    def is_alive(self) -> bool:
        return self.alive


def test_the_merge_step_starts_one_measurement_when_main_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    workspace, _ = _shared_checkout(tmp_path)
    main = ["aaa"]
    started: list[_Child] = []

    def spawn(_workspace: Path) -> _Child:
        started.append(_Child())
        return started[-1]

    refresher = quality_refresh.Refresher(workspace, lambda: main[0], spawn, QUALITY_HISTORY)
    step = quality_refresh.after_each_merge(lambda: "merged PR #1", refresher)
    assert step() == "merged PR #1"
    assert len(started) == 1
    step()
    assert len(started) == 1, "the same main is never measured twice"
    main[0] = "bbb"
    step()
    assert len(started) == 1, "a second measurement never starts while the first runs"
    started[0].alive = False
    main[0] = "ccc"
    step()
    assert len(started) == 2
    started[1].alive = False
    quality.keep_document(quality.documents_folder(), _doc("ddd"))
    main[0] = "ddd"
    step()
    assert len(started) == 2, "a commit already kept is not measured again"


def test_a_failed_start_never_fails_the_merge_step(tmp_path: Path) -> None:
    def broken(_workspace: Path) -> _Child:
        raise OSError

    (tmp_path / ".git").mkdir()
    refresher = quality_refresh.Refresher(tmp_path, lambda: "aaa", broken, QUALITY_HISTORY)
    assert quality_refresh.after_each_merge(lambda: "nothing to merge", refresher)() == "nothing to merge"


def test_no_measurement_starts_without_a_shared_checkout(tmp_path: Path) -> None:
    started: list[Path] = []

    def spawn(workspace: Path) -> _Child:
        started.append(workspace)
        return _Child()

    refresher = quality_refresh.Refresher(tmp_path / "absent", lambda: "aaa", spawn, QUALITY_HISTORY)
    assert not refresher.maybe_start()
    assert started == []


def test_the_child_keeps_the_document_of_main_newest_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    workspace, sha = _shared_checkout(tmp_path)
    assert quality_refresh.measure_main(workspace, QUALITY_HISTORY)
    kept = quality.kept_document(quality.documents_folder(), sha)
    assert kept is not None
    assert kept["commit"] == sha
    assert quality.latest(forms.quality_checkout_dir()) == kept
    assert quality_refresh.measure_main(workspace, QUALITY_HISTORY), (
        "a second run on a kept commit only reads it back"
    )


def test_a_refresh_of_a_new_commit_adds_one_history_line_and_a_repeat_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    workspace, sha = _shared_checkout(tmp_path)
    assert quality_refresh.measure_main(workspace, QUALITY_HISTORY)
    assert [r["commit"] for r in quality_history.read(quality.history_file())] == [sha]
    assert quality_refresh.measure_main(workspace, QUALITY_HISTORY)
    assert len(quality_history.read(quality.history_file())) == 1, "the same commit is recorded once"


def test_a_commit_kept_already_is_recorded_without_a_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    workspace, _ = _shared_checkout(tmp_path)
    quality.keep_document(quality.documents_folder(), _doc("eee"))
    refresher = quality_refresh.Refresher(workspace, lambda: "eee", lambda _w: _Child(), QUALITY_HISTORY)
    assert not refresher.maybe_start()
    assert [r["commit"] for r in quality_history.read(quality.history_file())] == ["eee"]


def test_only_one_child_measures_at_a_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    workspace, _ = _shared_checkout(tmp_path)
    lock_path = forms.state_dir() / quality_refresh.LOCK_FILE
    lock_path.parent.mkdir(parents=True)
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert not quality_refresh.measure_main(workspace, QUALITY_HISTORY)


def _no_figures(_workspace: Path, _commit: str) -> None:
    return None


def test_ci_figures_fill_the_coverage_grade_of_main_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    workspace, sha = _shared_checkout(tmp_path)
    assert quality_refresh.measure_main(workspace, QUALITY_HISTORY, fetch=_no_figures)
    kept = quality.kept_document(quality.documents_folder(), sha)
    assert kept is not None
    names = [m["module"] for m in kept["modules"]]

    def figures(_workspace: Path, commit: str) -> dict[str, object]:
        return {"commit": commit, "modules": dict.fromkeys(names, 92.0)}

    assert quality_refresh.measure_main(workspace, QUALITY_HISTORY, fetch=figures)
    filled = quality.kept_document(quality.documents_folder(), sha)
    assert filled is not None
    assert filled["system"]["coverage"] == 92.0
    assert filled["system"]["grades"]["coverage"] is not None
    assert all(m["coverage"] == 92.0 for m in filled["modules"])
    assert "coverage_missing" not in filled


def test_missing_ci_figures_leave_coverage_empty_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    workspace, sha = _shared_checkout(tmp_path)
    assert quality_refresh.measure_main(workspace, QUALITY_HISTORY, fetch=_no_figures)
    kept = quality.kept_document(quality.documents_folder(), sha)
    assert kept is not None
    assert kept["system"]["grades"]["coverage"] is None
    assert kept["coverage_missing"] == ci_coverage.NO_FIGURES


def test_the_quality_history_reaches_the_child_process_whole() -> None:
    """Issue #6435: the spawned child gets the history by name, so each step is a module-level function."""
    steps = (
        QUALITY_HISTORY.documents_of,
        QUALITY_HISTORY.kept_or_measured,
        QUALITY_HISTORY.record_in_history,
    )
    assert [step.__module__ for step in steps] == ["dev_org.entries.commands.quality"] * 3
    assert all(step.__qualname__ == step.__name__ for step in steps)
