"""A rebase conflict before the push ends the attempt ``conflict`` (DEL-R25)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest
from tests.test_delivery import FakeBoard, FakeEngine, FakeGateway, FakeGit

from dev_org.core.delivery import DeliveryError, DeliveryRunner
from dev_org.core.rebase_conflict import CONFLICT_REASON, conflict_message, conflicting_files

if TYPE_CHECKING:
    import pathlib


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=True)
    return done.stdout


def _commit(where: pathlib.Path, text: str, message: str) -> None:
    (where / "shared.md").write_text(text)
    _git(where, "add", ".")
    _git(where, "commit", "-m", message)


def _identity(where: pathlib.Path) -> None:
    _git(where, "config", "user.email", "test@dev-org.local")
    _git(where, "config", "user.name", "dev-org test")


def test_conflicting_files_keeps_order_and_drops_blanks_and_repeats() -> None:
    assert conflicting_files("a.py\n\nb.py\na.py\n") == ("a.py", "b.py")


def test_the_message_names_each_conflicting_file() -> None:
    line = conflict_message("devorg-t-GH-1-x", "boom", ("a.py", "b.py"))
    assert "conflicted in a.py, b.py" in line
    assert "undone, not force-resolved" in line


def test_a_conflict_before_the_push_is_undone_and_ends_the_attempt_conflict(tmp_path: pathlib.Path) -> None:
    """The rebase is undone, the work stays, and the error names the file and reason."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _identity(work)
    _git(work, "remote", "add", "origin", str(origin))
    _commit(work, "base\n", "init")
    _git(work, "push", "-u", "origin", "main")
    _git(work, "checkout", "-b", "devorg-t-GH-419-x")
    _commit(work, "branch side\n", "feat: branch side")
    other = tmp_path / "other"
    _git(tmp_path, "clone", str(origin), str(other))
    _identity(other)
    _commit(other, "main side\n", "chore: main side")
    _git(other, "push", "origin", "main")
    head = _git(work, "rev-parse", "HEAD")
    runner = DeliveryRunner(
        workspace=work,
        gateway=FakeGateway(board=FakeBoard(title="x"), git=FakeGit()),
        engine=FakeEngine(commit=False),
        engine_budget_s=30,
    )

    step = "_rebase_onto_main"  # the exact step under test
    with pytest.raises(DeliveryError) as raised:
        getattr(runner, step)(branch="devorg-t-GH-419-x")

    assert raised.value.reason == CONFLICT_REASON
    assert "conflicted in shared.md" in str(raised.value)
    assert _git(work, "rev-parse", "HEAD") == head
    assert (work / "shared.md").read_text() == "branch side\n"
