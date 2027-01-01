"""The quality history is rebuilt from the last commit of each past day on main (issue #1720)."""

from __future__ import annotations

import argparse
import fcntl
import os
import subprocess
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.entries.commands import quality as quality_cmd
from dev_org.foundation.state import forms
from dev_org.service.journal import quality_backfill

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _own_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test keeps its lock and history in a state folder of its own."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))


def _git(repo: Path, *args: str, when: str | None = None) -> str:
    env = {**os.environ, "GIT_AUTHOR_DATE": when or "", "GIT_COMMITTER_DATE": when or ""}
    if when is None:
        env.pop("GIT_AUTHOR_DATE")
        env.pop("GIT_COMMITTER_DATE")
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=env
    )
    return done.stdout.strip()


def _commit(repo: Path, body: str, when: str) -> str:
    (repo / "src" / "dev_org" / "a.py").write_text(body, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", when=when)
    return _git(repo, "rev-parse", "HEAD")


def _repo(tmp_path: Path) -> tuple[Path, list[str]]:
    """Main with two commits on 15 Dec, one on 17 Dec and one on 18 Dec."""
    repo = tmp_path / "repo"
    (repo / "src" / "dev_org").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    shas = [
        _commit(repo, "def f():\n    return 1\n", "2026-12-15T08:00:00+00:00"),
        _commit(repo, "def f():\n    return 2\n", "2026-12-15T20:00:00+00:00"),
        _commit(repo, "def f(x):\n    return x\n", "2026-12-17T09:00:00+00:00"),
        _commit(repo, "def g():\n    return 3\n", "2026-12-18T09:00:00+00:00"),
    ]
    return repo, shas


def _fake_measure(seen: list[Path]) -> Callable[[Path], dict[str, Any]]:
    def measure(checkout: Path) -> dict[str, Any]:
        seen.append(checkout)
        body = (checkout / "src" / "dev_org" / "a.py").read_text(encoding="utf-8")
        row = {"module": "a", "lines": len(body), "grade": "A"}
        return {"commit": "", "measured_at": "", "profile": "p", "layers": [], "system": {}, "modules": [row]}

    return measure


def test_each_past_day_s_last_commit_is_measured_oldest_first(tmp_path: Path) -> None:
    repo, shas = _repo(tmp_path)
    history = tmp_path / "state" / "quality-history.jsonl"
    seen: list[Path] = []
    added = quality_backfill.backfill(repo, 7, history, _fake_measure(seen), now=NOW)
    assert added == [shas[1], shas[2], shas[3]]
    records = quality_history.read(history)
    assert [r["measured_at"][:10] for r in records] == ["2026-12-15", "2026-12-17", "2026-12-18"]


def test_a_day_already_in_the_history_is_skipped_so_a_stopped_run_starts_again(tmp_path: Path) -> None:
    repo, shas = _repo(tmp_path)
    history = tmp_path / "state" / "quality-history.jsonl"
    live = {"commit": "live", "measured_at": "2026-12-18T23:00:00+00:00", "modules": {}, "system": {}}
    quality_history.append(history, live, now=NOW)
    assert quality_backfill.backfill(repo, 3, history, _fake_measure([]), now=NOW) == [shas[2]]
    assert quality_backfill.backfill(repo, 7, history, _fake_measure([]), now=NOW) == [shas[1]]
    assert quality_backfill.backfill(repo, 7, history, _fake_measure([]), now=NOW) == []
    records = quality_history.read(history)
    assert [r["commit"] for r in records] == [shas[1], shas[2], "live"]


def test_it_measures_in_a_throwaway_checkout_never_the_working_copy(tmp_path: Path) -> None:
    repo, shas = _repo(tmp_path)
    seen: list[Path] = []
    quality_backfill.backfill(repo, 7, tmp_path / "h.jsonl", _fake_measure(seen), now=NOW)
    assert seen
    assert all(not str(p).startswith(str(repo)) and not p.exists() for p in seen)
    assert _git(repo, "rev-parse", "HEAD") == shas[3]
    assert _git(repo, "status", "--porcelain") == ""
    assert len(_git(repo, "worktree", "list").splitlines()) == 1


def test_it_waits_for_a_running_measurement_and_holds_the_shared_lock(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    held: list[bool] = []

    def measure(checkout: Path) -> dict[str, Any]:
        with forms.quality_lock_file().open("w") as other:
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(False)
            except BlockingIOError:
                held.append(True)
        return _fake_measure([])(checkout)

    quality_backfill.backfill(repo, 7, tmp_path / "h.jsonl", measure, now=NOW)
    assert held == [True, True, True]


def test_a_rebuilt_record_is_marked_and_the_trend_shows_it_like_a_live_one(tmp_path: Path) -> None:
    repo, shas = _repo(tmp_path)
    history = tmp_path / "h.jsonl"
    quality_backfill.backfill(repo, 7, history, _fake_measure([]), now=NOW)
    records = quality_history.read(history)
    assert all(r["backfilled"] is True for r in records)
    assert all(datetime.fromisoformat(r["rebuilt_at"]).date() >= NOW.date() for r in records)
    trend = quality_history.module_trend(records, "a")
    assert [line[:20] for line in trend] == [
        f"2026-12-15  {shas[1][:8]}",
        f"2026-12-17  {shas[2][:8]}",
        f"2026-12-18  {shas[3][:8]}",
    ]


def test_a_day_rebuilt_between_kept_days_leaves_the_later_day_s_measures_alone(tmp_path: Path) -> None:
    history = tmp_path / "h.jsonl"

    def doc(commit: str, day: int, lines: int) -> dict[str, Any]:
        modules = [{"module": "a", "lines": lines}]
        when = f"2026-12-{day}T09:00:00+00:00"
        return {"commit": commit, "measured_at": when, "profile": "p", "layers": [], "system": {}} | {
            "modules": modules
        }

    quality_history.append(history, quality_history.record(doc("c1", 15, 1), []), now=NOW)
    kept = quality_history.read(history)
    quality_history.append(history, quality_history.record(doc("c3", 17, 1), kept), now=NOW)
    quality_backfill.insert(history, doc("c2", 16, 9), NOW.isoformat())
    trend = quality_history.module_trend(quality_history.read(history), "a")
    assert [line.split()[1] for line in trend] == ["c1", "c2", "c3"]
    assert "lines 9" in trend[1]
    assert "lines 1" in trend[2]


def test_the_command_rebuilds_with_the_real_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, shas = _repo(tmp_path)
    monkeypatch.chdir(repo)
    # The commits carry fixed dates, so the command must count its days back from a fixed one too.
    monkeypatch.setattr(quality_backfill, "backfill", partial(quality_backfill.backfill, now=NOW))
    args = argparse.Namespace(backfill=True, days="7", history=False, json=False, record=False)
    assert quality_cmd.quality_command(args) == 0
    records = quality_history.read(quality_cmd.history_path())
    assert [r["commit"] for r in records] == [shas[1], shas[2], shas[3]]
    assert all(r["backfilled"] and r["system"] for r in records)
    assert "rebuilt 3 day(s)" in capsys.readouterr().out
