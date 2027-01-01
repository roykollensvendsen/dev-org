"""The change history is read from origin/main, else HEAD, never a stale local main (issue #4143)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.core.observe.quality.quality import stability as quality_stability
from dev_org.entries.commands import quality as quality_command

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _commit(repo: Path, n: int) -> str:
    path = repo / "src" / "dev_org" / "model" / "board" / "board.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"X = {n}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"change {n}")
    return _git(repo, "rev-parse", "HEAD")


def _stale_main_repo(tmp_path: Path) -> tuple[Path, list[str]]:
    """Seven commits; local main stays at the first, HEAD at the second, origin/main at the last."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    shas = [_commit(repo, n) for n in range(7)]
    _git(repo, "update-ref", "refs/remotes/origin/main", shas[-1])
    _git(repo, "checkout", "-q", "-b", "work", shas[1])
    _git(repo, "branch", "-f", "main", shas[0])
    return repo, shas


def _painful_count(repo: Path) -> int:
    changes = quality_command.module_changes(quality_command.main_commits(repo), quality_profile.CLEAN)
    row = {"module": "model.board.board", "in_pain": True, "changes": changes.get("model.board.board", 0)}
    doc: dict[str, Any] = {"system": {}, "modules": [row]}
    quality_stability.mark_painful(doc)
    return int(doc["system"]["painful_count"])


def test_the_painful_count_follows_origin_main_when_local_main_is_behind(tmp_path: Path) -> None:
    repo, shas = _stale_main_repo(tmp_path)
    assert len(quality_command.main_commits(repo)) == 7
    assert _painful_count(repo) == 1
    assert quality_command.changes_from(repo) == {"ref": "origin/main", "commit": shas[-1]}


def test_without_origin_main_the_history_is_read_from_head_not_local_main(tmp_path: Path) -> None:
    repo, shas = _stale_main_repo(tmp_path)
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert quality_command.changes_from(repo) == {"ref": "HEAD", "commit": shas[1]}
    assert len(quality_command.main_commits(repo)) == 2
    assert _painful_count(repo) == 0


def test_the_report_names_the_ref_and_commit_it_counted_changes_from(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, shas = _stale_main_repo(tmp_path)
    row = {"grade": "A", "lines": 1, "over_10": 0, "coverage": None}
    doc = {"system": row, "layers": [], "modules": [], "changes_from": quality_command.changes_from(repo)}
    quality_command.print_lines(doc)
    assert f"changes counted from origin/main at {shas[-1][:8]}" in capsys.readouterr().out
