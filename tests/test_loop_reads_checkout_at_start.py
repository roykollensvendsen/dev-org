"""The loop's start guard judges the checkout as it was when the process started (issue #6178).

The rig shares its git folder with other checkouts, so a fetch in any of them
moves ``origin/main`` while the loop's setup still runs. Each test runs the real
``dev-org work --loop`` on a scratch repository, never the operator's (DEL-R38);
only the board and the delivery are stand-ins.
"""

from __future__ import annotations

import argparse
import subprocess
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org import board_wiring, checkout_staleness, cli
from dev_org.commands import workspace_round
from dev_org.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest


def _git(cwd: Path, *args: str) -> None:
    """Run one git command in a scratch repository."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stderr}"


def _commit(cwd: Path, name: str) -> None:
    """Add one file and commit it."""
    (cwd / name).write_text(name, encoding="utf-8")
    _git(cwd, "add", name)
    _git(cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", name)


def _rig_at_main(tmp_path: Path) -> tuple[Path, Path]:
    """A rig whose HEAD is ``origin/main``, and a second clone that can move main."""
    remote, rig, other = tmp_path / "remote.git", tmp_path / "rig", tmp_path / "other"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    _git(tmp_path, "clone", "-q", str(remote), str(rig))
    _git(rig, "checkout", "-q", "-b", "main")
    _commit(rig, "first")
    _git(rig, "push", "-q", "origin", "main")
    _git(tmp_path, "clone", "-q", str(remote), str(other))
    return rig, other


def _main_moves(rig: Path, other: Path) -> None:
    """Another checkout merges to main, and a fetch moves the rig's ``origin/main``."""
    _commit(other, "merged-meanwhile")
    _git(other, "push", "-q", "origin", "main")
    _git(rig, "fetch", "-q", "origin")


def _run_loop(monkeypatch: pytest.MonkeyPatch, rig: Path, during_setup: Callable[[str], None]) -> list[str]:
    """Run ``work --loop`` from ``rig`` on a board of one issue; give the issues it delivered."""
    monkeypatch.setattr(checkout_staleness, "_checkout_root", lambda: rig)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [issue("1")])
    # The label probe is the first step of the loop's setup; here main moves during it.
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", during_setup)
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    monkeypatch.setattr(workspace_round, "open_issues", lambda _repo: {"1"})
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda _repo, **_: lambda: "")
    monkeypatch.setattr(merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(merge_pass, "loop_propose_splits", lambda _repo, _fetch: lambda: "")
    delivered: list[str] = []

    def deliver(*_args: object, **_kwargs: object) -> int:
        delivered.append("1")
        return 0

    monkeypatch.setattr(cli, "_run_delivery", deliver)
    args = argparse.Namespace(repo="owner/repo", loop=True, interval=0.0, max_cycles=1, dry_run=False)
    cli.work(args)
    return delivered


def test_a_loop_current_at_start_delivers_when_main_moves_during_its_setup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criteria 1 and 2: main moves after the start, and the loop still delivers."""
    rig, other = _rig_at_main(tmp_path)

    delivered = _run_loop(monkeypatch, rig, lambda _repo: _main_moves(rig, other))

    assert delivered == ["1"]
    assert "behind origin/main" not in capsys.readouterr().out


def test_a_checkout_behind_when_the_process_starts_is_still_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: a rig already behind ``origin/main`` at the start delivers nothing."""
    rig, other = _rig_at_main(tmp_path)
    _main_moves(rig, other)

    delivered = _run_loop(monkeypatch, rig, lambda _repo: None)

    assert delivered == []
    assert "behind origin/main" in capsys.readouterr().out
