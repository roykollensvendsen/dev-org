"""Each attempt keeps its scratch files in its own folder (issue #1803)."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery import workspace
from dev_org.state import forms

if TYPE_CHECKING:
    from pathlib import Path


class _KilledError(BaseException):
    """Stands in for the loop killing an attempt (a signal raised mid-run)."""


def _attempt(ending: str, root: Path, system_tmp: Path) -> str:
    """An attempt that writes into its TMPDIR from a child process, then ends as ``ending``."""
    with workspace.attempt_tmp("GH-1", root) as folder:
        env = {**os.environ, "TMPDIR": str(folder)}
        code = "import tempfile; tempfile.mkdtemp(prefix='pytest-'); tempfile.mkstemp()"
        subprocess.run([sys.executable, "-c", code], env=env, check=True)
        assert any(p.name.startswith("pytest-") for p in folder.iterdir())
        assert not any(system_tmp.iterdir())
        if ending == "killed":
            raise _KilledError
        return ending


@pytest.mark.parametrize("ending", ["ready", "draft", "no-pr", "killed"])
def test_attempt_leaves_nothing_in_its_folder_or_tmp(tmp_path: Path, ending: str) -> None:
    root, system_tmp = tmp_path / "state-tmp", tmp_path / "system-tmp"
    system_tmp.mkdir()
    if ending == "killed":
        with pytest.raises(_KilledError):
            _attempt(ending, root, system_tmp)
    else:
        assert _attempt(ending, root, system_tmp) == ending
    assert list(root.iterdir()) == []
    assert list(system_tmp.iterdir()) == []


def test_delivery_entry_runs_in_its_own_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forms, "attempt_tmp_dir", lambda: tmp_path / "tmp")
    seen: list[bool] = []

    @workspace.with_attempt_tmp
    def run(*, external_id: str) -> int:
        seen.append(workspace.attempt_tmp_path(external_id).is_dir())
        return 0

    assert run(external_id="GH-7") == 0
    assert seen == [True]
    assert not (tmp_path / "tmp" / "GH-7").exists()


def test_sweep_removes_only_dead_attempts_and_reports(tmp_path: Path) -> None:
    root = tmp_path / "tmp"
    dead = root / "GH-1"
    dead.mkdir(parents=True)
    (dead / ".owner").write_text("999999999", encoding="utf-8")
    (dead / "junk").write_bytes(b"x" * 100)
    events: list[tuple[str, dict[str, object]]] = []
    with workspace.attempt_tmp("GH-2", root) as live:
        count, freed = workspace.sweep_attempt_tmp(lambda k, d: events.append((k, d)), root)
        assert live.is_dir()
    assert (count, not dead.exists()) == (1, True)
    assert freed >= 100
    assert events[0][0] == "tmp.swept"
    assert events[0][1]["removed"] == 1


def test_sweep_never_walks_outside_its_own_folder(tmp_path: Path) -> None:
    outside = tmp_path / "pytest-of-roy"
    outside.mkdir()
    count, _ = workspace.sweep_attempt_tmp(lambda *_: None, tmp_path / "tmp")
    assert count == 0
    assert outside.is_dir()


_SWEEP_ELSEWHERE = (
    "import sys, pathlib; from dev_org.core.delivery import workspace; "
    "print(workspace.sweep_attempt_tmp(lambda *_: None, pathlib.Path(sys.argv[1]))[0])"
)


def test_a_restarted_loop_never_sweeps_the_folder_the_checks_run_in(tmp_path: Path) -> None:
    """Issue #3756: a loop restart swept an attempt's folder while its checks still ran there."""
    root = tmp_path / "tmp"
    held = root / "GH-3756"
    (held / "repo-checks").mkdir(parents=True)  # made by the checks, with no owner mark
    with workspace.held_attempt_tmp(held):
        here = workspace.sweep_attempt_tmp(lambda *_: None, root)[0]
        run = [sys.executable, "-c", _SWEEP_ELSEWHERE, str(root)]
        elsewhere = subprocess.run(run, capture_output=True, text=True, check=True).stdout.strip()
        assert (here, elsewhere, (held / "repo-checks").is_dir()) == (0, "0", True)
    assert workspace.sweep_attempt_tmp(lambda *_: None, root)[0] == 1
