"""A rebase conflict ends the attempt as ``conflict`` and names its files (DEL-R25)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core import rebase_conflict
from dev_org.core.delivery import DeliveryError

if TYPE_CHECKING:
    from pathlib import Path


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_real_rebase_conflict_names_its_files(tmp_path: Path) -> None:
    """Git's own conflict output yields the file names, which the old tail cut off."""
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.py").write_text("base\n")
    _git(tmp_path, "add", "a.py")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "work")
    (tmp_path / "a.py").write_text("work\n")
    _git(tmp_path, "commit", "-qam", "work")
    _git(tmp_path, "checkout", "-q", "main")
    (tmp_path / "a.py").write_text("main\n")
    _git(tmp_path, "commit", "-qam", "main")
    _git(tmp_path, "checkout", "-q", "work")
    done = _git(tmp_path, "rebase", "main")
    _git(tmp_path, "rebase", "--abort")
    assert done.returncode != 0
    found = rebase_conflict.detail(done.stdout, done.stderr)
    assert found.startswith("conflicting files: a.py")


def test_a_conflict_end_carries_the_conflict_reason() -> None:
    """The message says the rebase was undone, and the reason is the counted ``conflict``."""
    error = DeliveryError(
        rebase_conflict.message("b", "conflicting files: x.py"), reason=rebase_conflict.REASON
    )
    assert error.reason == "conflict"
    assert "undid its rebase" in str(error)
    assert "x.py" in str(error)


def test_output_without_conflict_lines_keeps_the_tail() -> None:
    """A failed rebase that names no file still reports something."""
    assert rebase_conflict.detail("", "") == "conflict"
    assert rebase_conflict.files_in("CONFLICT (content): Merge conflict in src/b.py\nx") == ["src/b.py"]
