"""Modules that change together in merged commits, read from a tiny git repository (issue #3743)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core.observe.quality.quality import groom as quality_groom
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.commands import quality as quality_command

if TYPE_CHECKING:
    from pathlib import Path


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo: Path, files: list[str], n: int) -> None:
    for name in files:
        path = repo / "src" / "dev_org" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"X = {n}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"change {n}")


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    for n in range(5):
        _commit(repo, ["core/board.py", "gateway/local.py"], n)
    for n in range(5, 9):
        _commit(repo, ["core/board.py", "tui/view.py", "tui/other.py"], n)
    return repo


def test_a_pair_from_five_commits_is_found_and_one_from_four_is_left_out(tmp_path: Path) -> None:
    commits = quality_command.main_commits(_repo(tmp_path))
    pairs = quality_history.change_coupling(commits, quality_profile.CLEAN)
    assert [p["modules"] for p in pairs] == [["core.board", "gateway"]]
    assert pairs[0]["commits"] == 5
    assert pairs[0]["share"] == {"core.board": 0.56, "gateway": 1.0}


def test_the_cleanup_issue_lists_the_pairs_that_change_together(tmp_path: Path) -> None:
    commits = quality_command.main_commits(_repo(tmp_path))
    doc = {"change_coupling": quality_history.change_coupling(commits, quality_profile.CLEAN)}
    facts = quality_groom.coupled_facts(doc)
    finding = quality_groom.Finding(
        module="core.board", measure="complexity", grade="E", value=3.0, target=0.0, skill="x"
    )
    _title, body = quality_groom.issue_text(finding, facts)
    assert "- core.board and gateway: 5 merged commits together, 56% of core.board's" in body
