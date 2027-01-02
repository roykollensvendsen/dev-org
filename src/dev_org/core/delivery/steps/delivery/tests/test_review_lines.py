"""Each line comment of the owner's change request reaches the new attempt (GIT-R28, issue #6820).

The owner's change request says where the change is wanted through its line
comments. These tests read the reviews as GitHub answers them, through the
GitHub adapter, and run one delivery, so the brief the engine receives is
the one the real flow builds: the review's words, then each of its line
comments as its file, its line and its words.
"""

from __future__ import annotations

import pathlib

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit, _git_out

OWNER = "acme"
WORDS = "Round the totals to whole kroner."
REVIEW = {"id": 2, "user": {"login": OWNER}, "state": "CHANGES_REQUESTED", "body": WORDS, "commit_id": "c1"}
EARLIER = {
    "id": 1,
    "user": {"login": OWNER},
    "state": "CHANGES_REQUESTED",
    "body": "Old words.",
    "commit_id": "c0",
}


def _line(path: str, line: int, words: str, *, review: int = 2, login: str = OWNER) -> dict[str, object]:
    """One line comment as GitHub's pull request comments answer gives it."""
    return {
        "pull_request_review_id": review,
        "user": {"login": login},
        "path": path,
        "line": line,
        "body": words,
    }


def _github(
    monkeypatch: pytest.MonkeyPatch, reviews: list[dict[str, object]], comments: list[dict[str, object]]
) -> GitHubAdapter:
    """The GitHub adapter over a fake answer: these reviews and these line comments."""
    adapter = GitHubAdapter(app_id=1, private_key_path="/nonexistent.pem", repo=f"{OWNER}/shop")

    def answer(method: str, path: str, **_: object) -> list[dict[str, object]]:
        del method
        return reviews if "/reviews" in path else comments

    monkeypatch.setattr(adapter, "_api_list", answer)
    return adapter


class _EngineSees:
    """An engine that keeps the brief it was given."""

    def __init__(self) -> None:
        self.brief = ""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        del task, attempt, budget
        self.brief = mandate
        return _git_out(pathlib.Path(workspace), "commit", "--allow-empty", "-m", "docs: Improve docs")


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    for args in (
        ("init", "-b", "main"),
        ("config", "user.email", "test@dev-org.local"),
        ("config", "user.name", "dev-org test"),
        ("commit", "--allow-empty", "-m", "init"),
    ):
        _git_out(tmp_path, *args)
    return tmp_path


def _brief(workspace: pathlib.Path, github: GitHubAdapter) -> str:
    """The brief one delivery's engine receives, with the reviews read through ``github``."""

    class _Reviewed(FakeGateway):
        def pull_request_reviews(self, *, branch: str) -> list[dict[str, object]]:
            del branch
            return github.pr_reviews(pr="7")

    engine = _EngineSees()
    gateway = _Reviewed(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,  # type: ignore[arg-type]
        engine_budget_s=30,
        operator_login=OWNER,
    )
    runner.deliver(external_id="GH-78")
    return engine.brief


def test_each_line_comment_reaches_the_brief(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    comments = [_line("src/totals.py", 12, "Round here."), _line("src/a.py", 3, "And show the symbol.")]

    brief = _brief(workspace, _github(monkeypatch, [REVIEW], comments))

    told = brief.split(WORDS, 1)[1].strip().splitlines()
    assert told == ["- src/totals.py:12 Round here.", "- src/a.py:3 And show the symbol."]


def test_only_the_owners_change_request_lines_reach_the_brief(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    comments = [
        _line("src/old.py", 1, "From the earlier review.", review=1),
        _line("src/other.py", 2, "From a passer-by.", login="passer-by"),
        _line("src/totals.py", 12, "Round here."),
    ]

    brief = _brief(workspace, _github(monkeypatch, [EARLIER, REVIEW], comments))

    assert brief.split(WORDS, 1)[1].strip() == "- src/totals.py:12 Round here."
    assert "earlier review" not in brief
    assert "passer-by" not in brief


def test_a_review_without_lines_keeps_the_brief(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    brief = _brief(workspace, _github(monkeypatch, [REVIEW], []))

    assert brief.endswith(f"\n\n{WORDS}")
