"""A red draft is brought up to date when main changed how its checks are chosen (issue #6121).

PR #6117 (issue #6101) was cut from main at e8967c5e5. Before its checks ran,
main got e2fc86bbf, which stopped the quick checks from asking the type
checker about test folders it skips. The branch lacked that fix, so the
module job failed on 166 untyped test files and the draft was kept red for a
failure it did not cause. These tests replay that case through the GitHub
adapter's reads and the loop's round of looks at waiting drafts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.adapters.gateway.github.plan_change import main_touched
from dev_org.core.merge.drafts.ready_on_ci import (
    FROM_MAIN_EVENT,
    KEPT_DRAFT,
    PLAN_CHANGED,
    PLAN_FILES,
    WAITING,
    WaitingDraft,
)
from dev_org.core.merge.drafts.ready_on_ci_round import RED_EVENT, WaitingDrafts, look_round

if TYPE_CHECKING:
    from pathlib import Path

#: The draft's head before and after it is brought up to date with main.
_OLD_HEAD = "e9bd1be7d"
_NEW_HEAD = "f00dfeed1"
#: The module job's log on PR #6117: mypy's own failure, never a failed test.
_MYPY_LOG = (
    "src/dev_org/core/board/loop/board_loop/tests/test_board.py:12: error: Function is missing a type annotation\n"
    "Found 412 errors in 166 files (checked 1177 source files)"
)


class _PrSixOneOneSeven(GitHubCiMixin):
    """GitHub's answers for draft PR #6117, whose head sits on main's ``e8967c5e5``.

    ``main_files`` are the files main changed since the head left it; once
    the draft is brought up to date its head holds them all.
    """

    repo = "owner/repo"
    host = "api.github.com"

    def __init__(self, main_files: list[str]) -> None:
        self.head = _OLD_HEAD
        self.main_files = main_files
        self.rebased: list[str] = []
        self.edits: list[str] = []

    def rebase_pr(self, *, pr: str) -> bool:
        self.rebased.append(pr)
        self.head = _NEW_HEAD
        self.main_files = []
        return True

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        del body
        self.edits.append(pr)

    def _api(self, method: str, path: str, *, body: Any = None) -> Any:
        del method, body
        return self._answer(path.removeprefix("/repos/owner/repo/").partition("?")[0])

    def _answer(self, path: str) -> Any:
        """One recorded read: the draft, its red checks, its jobs and main's comparison."""
        failed = [
            {"id": 1, "name": "module-tests", "status": "completed", "conclusion": "failure"},
            {"id": 2, "name": "checks (3.14)", "status": "completed", "conclusion": "failure"},
        ]
        answers: dict[str, Any] = {
            "pulls/6117": {
                "state": "open",
                "draft": True,
                "head": {"sha": self.head},
                "base": {"sha": "e8967c5e5", "ref": "main"},
            },
            f"commits/{self.head}/check-runs": {"check_runs": failed},
            "actions/jobs/1": {"id": 1, "run_id": 5, "steps": []},
            "actions/jobs/2": {"id": 2, "run_id": 5, "steps": []},
            "actions/runs": {"workflow_runs": []},
            f"compare/{self.head}...main": {
                "ahead_by": 1 if self.main_files else 0,
                "files": [{"filename": name} for name in self.main_files],
            },
        }
        return answers[path]

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()

    def _job_log(self, job_id: str) -> str:
        return _MYPY_LOG if job_id == "1" else "module-tests failed"

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return {"module-tests": "failure", "checks (3.14)": "failure"}

    def pr_head(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "open", "merged": False, "head": self.head, "draft": True}


def _register(tmp_path: Path) -> WaitingDrafts:
    """The register of waiting drafts, holding PR #6117 on its old head."""
    register = WaitingDrafts(tmp_path / "waiting.json")
    closing = "Closes #6101"
    register.add(WaitingDraft(pr="6117", head=_OLD_HEAD, criteria={"1": "t::a"}, closing_line=closing))
    return register


def _events() -> tuple[list[tuple[str, dict[str, object]]], Any]:
    """A list the round's events land in, and the emit that fills it."""
    seen: list[tuple[str, dict[str, object]]] = []
    return seen, lambda name, payload: seen.append((name, payload))


def test_a_red_draft_behind_a_change_to_the_check_plan_is_brought_up_to_date(tmp_path: Path) -> None:
    github = _PrSixOneOneSeven(["pyproject.toml", "src/dev_org/core/module_tests.py"])
    register = _register(tmp_path)
    seen, emit = _events()
    assert look_round(github, emit, register) == {"6117": WAITING}
    assert github.rebased == ["6117"]
    assert github.edits == []
    assert (FROM_MAIN_EVENT, PLAN_CHANGED) in [(name, payload.get("why")) for name, payload in seen]
    assert RED_EVENT not in [name for name, _ in seen]
    assert register.get("6117") is not None


def test_a_draft_red_again_after_the_update_is_kept_red(tmp_path: Path) -> None:
    github = _PrSixOneOneSeven(["scripts/ci_changes.py"])
    register = _register(tmp_path)
    _, emit = _events()
    look_round(github, emit, register)
    seen, emit = _events()
    assert look_round(github, emit, register) == {"6117": KEPT_DRAFT}
    assert github.rebased == ["6117"]
    assert RED_EVENT in [name for name, _ in seen]


def test_a_red_draft_whose_head_holds_every_plan_change_is_kept_red(tmp_path: Path) -> None:
    github = _PrSixOneOneSeven(["README.md", "src/dev_org/core/flow/run.py"])
    seen, emit = _events()
    assert look_round(github, emit, _register(tmp_path)) == {"6117": KEPT_DRAFT}
    assert github.rebased == []
    assert RED_EVENT in [name for name, _ in seen]


def test_a_comparison_without_new_commits_never_counts() -> None:
    assert main_touched({"ahead_by": 0, "files": [{"filename": "pyproject.toml"}]}, PLAN_FILES) is False
    assert main_touched({"ahead_by": 2, "files": [{"filename": ".github/workflows/checks.yml"}]}, PLAN_FILES)
