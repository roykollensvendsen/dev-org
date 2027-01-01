"""A clash with a mend's fix on main keeps main's side (issue #4243).

PR #4238 renamed a test that the mend of issue #4233 had renamed on main from
the same base. The conflict step sent it back to its engine, whose only job
was to drop a fix main already had. Now a hand-written clash that only mend
commits wrote on main keeps main's side, and the trace says so.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.github.mend_side import main_hunk_lines
from dev_org.core.merge.main_watch.main_watch import TITLE_MARK
from dev_org.core.merge.steps.merge.conflict_resolve import CONFLICT_STEP, ENGINE_STEP, hand_on
from dev_org.model.names.branches import MEND_TITLE_MARK

if TYPE_CHECKING:
    import pathlib

    import pytest

TESTS = "tests/test_generators.py"
BASE = "def test_a():\n    pass\n\n\ndef test_a():\n    pass\n\n\ndef test_kept():\n    pass\n"
MAIN = BASE.replace(
    "def test_a():\n    pass\n\n\ndef test_kept",
    "def test_naming_its_rewrite():\n    pass\n\n\ndef test_kept",
)
BRANCH = BASE.replace(
    "def test_a():\n    pass\n\n\ndef test_kept",
    "def test_that_names_its_own():\n    pass\n\n\ndef test_kept",
)
MEND_ISSUE = "4233"
OTHER_ISSUE = "4100"


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _commit(repo: pathlib.Path, text: str, message: str) -> None:
    (repo / TESTS).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)


def _two_renames(tmp_path: pathlib.Path, main_issue: str) -> pathlib.Path:
    """A repository where ``work`` and ``main`` renamed the same test differently from one base."""
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "t")
    _commit(repo, BASE, "base")
    _git(repo, "checkout", "-b", "work")
    (repo / "mover.py").write_text("moved = True\n", encoding="utf-8")
    _commit(repo, BRANCH + "\n\ndef test_branch_only():\n    pass\n", "test: Rename the clashing test\n")
    _git(repo, "checkout", "main")
    _commit(repo, MAIN, f"fix: Give the second test its own name\n\nIssue: {main_issue}\n")
    return repo


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def __call__(self, event: str, payload: dict[str, object], message: str) -> None:
        del message
        self.events.append((event, payload))


def _adapter(tmp_path: pathlib.Path, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> GitHubAdapter:
    """An adapter whose origin is a bare copy of ``repo``, with PR #4238 open on ``work``."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "clone", "--bare", str(repo), str(origin))
    adapter = GitHubAdapter(app_id=1, private_key_path="/nonexistent", repo=str(origin))
    monkeypatch.setattr(adapter, "list_open_prs", lambda: [{"number": 4238, "branch": "work"}])
    titles = {MEND_ISSUE: "Main is red: two tests share a name", OTHER_ISSUE: "Tests reach the mover"}
    monkeypatch.setattr(adapter, "read_issue", lambda number: {"title": titles[number]})
    monkeypatch.setattr(adapter, "conflict_hunks", _one_hunk)
    monkeypatch.setattr(adapter, "return_to_engine", _taken_back)
    return adapter


def _one_hunk(*, pr: str) -> list[str]:
    del pr
    return [f"{TESTS}:5-6"]


def _taken_back(*, pr: str, hunks: object) -> bool:
    del pr, hunks
    return True


def test_a_clash_with_a_mend_rename_keeps_mains_side_and_is_pushed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _two_renames(tmp_path, MEND_ISSUE)
    adapter = _adapter(tmp_path, repo, monkeypatch)
    step = hand_on(adapter, "4238", _Recorder())
    assert step == CONFLICT_STEP
    origin = tmp_path / "origin.git"
    pushed = _git(origin, "show", f"work:{TESTS}")
    assert "test_naming_its_rewrite" in pushed
    assert "test_that_names_its_own" not in pushed
    assert "test_branch_only" in pushed
    assert _git(origin, "show", "work:mover.py") == "moved = True\n"
    assert _git(origin, "merge-base", "work", "main") == _git(origin, "rev-parse", "main")


def test_a_hand_written_clash_with_no_mend_on_main_still_goes_to_its_engine(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _two_renames(tmp_path, OTHER_ISSUE)
    adapter = _adapter(tmp_path, repo, monkeypatch)
    before = _git(tmp_path / "origin.git", "rev-parse", "work")
    record = _Recorder()
    assert hand_on(adapter, "4238", record) == ENGINE_STEP
    assert [event for event, _ in record.events] == [
        "merge.conflict_repair_failed",
        "merge.conflict_returned",
    ]
    assert record.events[0][1]["step"] == "rebase"
    assert _git(tmp_path / "origin.git", "rev-parse", "work") == before


def test_a_mend_clash_with_no_mend_recognized_still_returns_to_its_engine(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the mend rule, the same clash returned, so a wrong is_mend must not change that."""
    repo = _two_renames(tmp_path, MEND_ISSUE)
    adapter = _adapter(tmp_path, repo, monkeypatch)
    monkeypatch.setattr(adapter, "read_issue", lambda _: {"title": ""})
    before = _git(tmp_path / "origin.git", "rev-parse", "work")
    assert hand_on(adapter, "4238", _Recorder()) == ENGINE_STEP
    assert _git(tmp_path / "origin.git", "rev-parse", "work") == before


def test_the_trace_names_the_pr_and_the_hunk_that_kept_the_mends_side(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _two_renames(tmp_path, MEND_ISSUE)
    adapter = _adapter(tmp_path, repo, monkeypatch)
    record = _Recorder()
    hand_on(adapter, "4238", record)
    kept = [payload for event, payload in record.events if event == "merge.conflict_mend_side"]
    assert kept == [{"pr": "4238", "hunks": [f"{TESTS}:5-5"]}]


def test_the_conflict_step_reads_the_same_mend_title_the_main_watch_writes() -> None:
    assert MEND_TITLE_MARK == TITLE_MARK


def test_the_hunk_lines_count_main_side_and_skip_the_branch_side() -> None:
    marked = (
        "a\n<<<<<<< main\nm1\nm2\n=======\nb1\n>>>>>>> work\nc\n<<<<<<< main\n=======\nb2\n>>>>>>> work\n"
    )
    assert main_hunk_lines(marked) == [(2, 3), (5, 5)]
