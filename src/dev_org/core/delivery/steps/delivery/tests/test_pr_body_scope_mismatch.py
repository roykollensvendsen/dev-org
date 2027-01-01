"""The details name each path What changed claims but the change left alone (GIT-R34, issue #6136).

The engine writes ``## What changed`` from memory and can claim a file it
never edited; a reviewer who trusted that text was misled, and nothing
caught it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin, PrFacts
from dev_org.model.board.lifecycle import attempt_outcome

if TYPE_CHECKING:
    import pathlib

_LINE = "The text names {}, which this change does not touch."


class _Writer(PrBodyMixin):
    """The body writer for a made-up delivery in ``root``, which changed ``changed``."""

    engine_budget_s = 600
    engine_name, model, session_id = "claude-code", "claude-opus-5-5", "ses-1"

    def __init__(self, root: pathlib.Path, changed: list[str]) -> None:
        self.root, self.changed = root, changed

    def _now(self) -> datetime:
        return datetime(2026, 12, 30, 12, 0, tzinfo=UTC)

    def _active_dir(self) -> pathlib.Path:
        return self.root

    def _git(self, *args: str) -> str:
        del args  # no git in this test
        return ""

    def _changed_paths(self, branch: str) -> list[str]:
        del branch  # no git in this test
        return self.changed

    def body(self, facts: PrFacts, report: EngineReport) -> str:
        """The whole pull request body for ``facts`` and ``report``."""
        return self._pr_body(facts, report=report, budget_s=600)


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A made-up repository with a few files in two folders."""
    for name in ("src/app/core.py", "src/app/view.py", "docs/guide.md", "README.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    return tmp_path


def _body(root: pathlib.Path, changed: list[str], said: tuple[str, ...]) -> str:
    """The body of a delivery that changed ``changed`` and said ``said`` under What changed."""
    facts = PrFacts("GH-1", "b", "T", {}, "abc", attempt_outcome(evidence=()))
    report = EngineReport(intent=("Make it so.",), changed=said)
    return _Writer(root, changed).body(facts, report)


def _details(body: str) -> str:
    """The details part of the body."""
    return body.split("## The details", 1)[1]


def test_a_named_repository_path_the_branch_left_alone_gets_one_line_each(tmp_path: pathlib.Path) -> None:
    """AC1: each named but untouched repository path gets the line in the details, once."""
    said = ("Changed `src/app/view.py` and docs/guide.md.", "Also src/app/view.py again.")
    details = _details(_body(_repo(tmp_path), ["src/app/core.py"], said))
    assert details.count(_LINE.format("src/app/view.py")) == 1
    assert details.count(_LINE.format("docs/guide.md")) == 1


def test_changed_paths_folders_of_changes_and_plain_words_add_no_line(tmp_path: pathlib.Path) -> None:
    """AC2: a changed path, a folder holding a change, and words that are no path add nothing."""
    said = (
        "Changed src/app/core.py in the src/app/ folder.",
        "The function `_pr_body` now calls untouched_lines() and works. See README for more.",
        "It mentions src/app/missing.py, which is not in the repository.",
    )
    body = _body(_repo(tmp_path), ["src/app/core.py"], said)
    assert "which this change does not touch" not in body


def test_a_later_commit_that_touches_the_path_removes_its_line(tmp_path: pathlib.Path) -> None:
    """AC3: the body is worked out again from the branch's files, so touching the path drops the line."""
    root, said = _repo(tmp_path), ("Changed src/app/view.py.",)
    assert _LINE.format("src/app/view.py") in _body(root, ["src/app/core.py"], said)
    assert _LINE.format("src/app/view.py") not in _body(root, ["src/app/core.py", "src/app/view.py"], said)
