"""The engine's report is read and removed, and never committed (GIT-R27, issue #6245).

The engine leaves ``.devorg/report.json`` in the working copy at the end of
its turn. A project that does not ignore ``.devorg/`` would otherwise carry
the report into a commit, and through the pull request onto main. These tests
run the runner's own ``deliver`` on a real git copy with a bare origin and no
ignore file, for both ways a commit is made: the engine's own commit of
everything, and the leftover commit dev-org makes for it (GIT-R8).
"""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.steps.delivery.engine_report import SCHEMA
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _repo
from dev_org.core.delivery.steps.delivery.tests.test_uncommitted_work_kept import _git, _project, _runner
from dev_org.model.contracts.adapter_contracts.engine import REPORT_PATH

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Attempt, Task

REPORT = str(REPORT_PATH)
INTENT = "The note says what the docs are for."


def _write_report(workspace: str) -> None:
    """Leave the engine's report in the working copy, as every engine does."""
    place = pathlib.Path(workspace) / REPORT_PATH
    place.parent.mkdir(parents=True, exist_ok=True)
    report = {"schema": SCHEMA, "intent": [INTENT], "changed": [], "weak_points": [], "criteria": {}}
    place.write_text(json.dumps(report), encoding="utf-8")


class _CommitsEverything(ScriptedEngine):
    """An engine that writes its change and its report, then commits everything with ``git add -A``."""

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Write a note and the report, commit the whole tree, and return the commit."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "docs" / "note.md").write_text("What the docs are for.\n", encoding="utf-8")
        _write_report(workspace)
        _git(where, "add", "-A")
        _git(where, "commit", "-m", "docs: Say what the docs are for")
        return _git(where, "rev-parse", "HEAD")[1]


class _LeavesItUncommitted(ScriptedEngine):
    """The scripted engine that leaves its change uncommitted, with its report beside it."""

    def __init__(self) -> None:
        """Start having made no leftover commit."""
        super().__init__()
        self.leftover = ""

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Write the report, then let the scripted run and dev-org's finishing step commit the rest."""
        _write_report(workspace)
        self.leftover = super().deliver_issue(task, attempt, mandate, budget, workspace)
        return self.leftover


def _committed_anywhere(origin: pathlib.Path, branch: str, path: str) -> list[str]:
    """The commits on the pushed branch, from main up, whose tree holds ``path``."""
    _, commits = _git(origin, "rev-list", f"main..{branch}")
    return [sha for sha in commits.split() if _git(origin, "cat-file", "-e", f"{sha}:{path}")[0] == 0]


def test_report_not_on_pushed_branch_when_engine_commits_everything(tmp_path: pathlib.Path) -> None:
    """AC1: an engine that commits the whole tree, report included, pushes a branch without it."""
    _repo(tmp_path)
    runner = _runner(tmp_path, _CommitsEverything())

    result = runner.deliver(external_id="GH-6245")

    branch = str(result["branch"])
    origin = tmp_path / "origin.git"
    assert _git(origin, "cat-file", "-e", f"{branch}:docs/note.md")[0] == 0, "the change itself was lost"
    assert _committed_anywhere(origin, branch, REPORT) == [], "GIT-R27: the report reached a pushed commit"
    assert not (tmp_path / "trees" / branch / REPORT_PATH).exists(), "the report stayed in the working copy"


def test_leftover_commit_leaves_report_out_and_report_is_removed(tmp_path: pathlib.Path) -> None:
    """AC2: dev-org's leftover commit stages the change but not the report, which is read and removed."""
    _project(tmp_path)
    engine = _LeavesItUncommitted()

    result = _runner(tmp_path, engine).deliver(external_id="GH-5250")

    branch = str(result["branch"])
    tree = tmp_path / "trees" / branch
    _, leftover_files = _git(tree, "show", "--name-only", "--format=", engine.leftover)
    assert leftover_files, "dev-org made no leftover commit"
    assert REPORT not in leftover_files.split(), "GIT-R8: the leftover commit staged the engine's report"
    assert _committed_anywhere(tmp_path / "origin.git", branch, REPORT) == []
    assert not (tree / REPORT_PATH).exists(), "GIT-R27: the report stayed in the working copy after reading"
    assert _git(tree, "status", "--porcelain")[1] == "", "the working copy was left dirty"
