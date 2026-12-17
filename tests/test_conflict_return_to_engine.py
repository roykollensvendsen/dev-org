"""A pull request in conflict goes back to its engine instead of waiting (issue #1441)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core import draft_retry
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github_sent_back import CONFLICT_HEADING, ConflictReturnMixin, sent_back_source

if TYPE_CHECKING:
    from pathlib import Path


class FakeGitHub(ConflictReturnMixin):
    """A GitHub client double: one open delivery PR, its comments and labels."""

    def __init__(self, head: str = "abc123") -> None:
        self.head = head
        self.comments: dict[str, list[str]] = {}
        self.labels: dict[str, list[str]] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {
                "number": "7",
                "branch": "devorg/42-fix-it",
                "head_sha": self.head,
                "draft": False,
                "labels": self.labels.get("7", []),
            }
        ]

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id.removeprefix("GH-"), []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id.removeprefix("GH-"), []).append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.setdefault(external_id.removeprefix("GH-"), []).append(label)

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr
        return []


def test_github_gateway_offers_return_to_engine() -> None:
    assert callable(getattr(GitHubAdapter, "return_to_engine", None))


def test_return_to_engine_comments_hunks_and_puts_issue_back() -> None:
    github = FakeGitHub()
    assert github.return_to_engine(pr="7", hunks=("src/a.py:10-14",)) is True
    (comment,) = github.comments["7"]
    assert "src/a.py:10-14" in comment
    assert "abc123" in comment
    assert github.labels["42"] == ["ready"]
    # A second pass on the same head neither comments again nor counts a round.
    assert github.return_to_engine(pr="7", hunks=("src/a.py:10-14",)) is True
    assert len(github.comments["7"]) == 1


def test_loop_reads_the_send_back_and_redelivers_with_the_conflict() -> None:
    github = FakeGitHub()
    github.return_to_engine(pr="7", hunks=("src/a.py:10-14",))

    class Issue:
        external_id = "GH-42"
        has_open_pr = True

    sent = sent_back_source(lambda: github)(Issue())  # type: ignore[arg-type]
    assert sent is not None
    assert sent.heading == CONFLICT_HEADING
    assert "src/a.py:10-14" in sent.review.body
    github.head = "def456"  # the re-delivery pushed: the send-back is answered
    assert sent_back_source(lambda: github)(Issue()) is None  # type: ignore[arg-type]


def test_twice_sent_back_and_still_in_conflict_waits_for_a_person() -> None:
    github = FakeGitHub(head="aaa111")
    assert github.return_to_engine(pr="7", hunks=()) is True
    github.head = "bbb222"
    assert github.return_to_engine(pr="7", hunks=()) is True
    github.head = "ccc333"
    assert github.return_to_engine(pr="7", hunks=()) is False
    assert "needs:human" in github.labels["42"]
    assert "needs:human" in github.labels["7"]
    assert "2 times" in github.comments["7"][-1]
    # Once it waits for a person, later passes leave it alone.
    assert github.return_to_engine(pr="7", hunks=()) is False
    assert len(github.comments["7"]) == 3


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _commit(folder: Path, name: str, text: str, message: str) -> None:
    (folder / name).write_text(text)
    _git(folder, "add", name)
    _git(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message)


def test_redelivery_starts_from_main_with_the_old_commits_and_replaces_the_branch(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    first = tmp_path / "first"
    subprocess.run(["git", "clone", "-q", str(origin), str(first)], check=True)
    _commit(first, "base.txt", "base\n", "base")
    _git(first, "push", "-q", "origin", "HEAD:main")
    branch = "devorg/42-fix-it"
    _git(first, "checkout", "-qb", branch)
    _commit(first, "work.txt", "work\n", "the old branch's work")
    _git(first, "push", "-q", "origin", branch)
    _git(first, "checkout", "-q", "main")
    _commit(first, "main.txt", "main moved\n", "main moves on")
    _git(first, "push", "-q", "origin", "main")

    # The re-delivery in a fresh clone: the branch base is the old branch.
    again = tmp_path / "again"
    subprocess.run(["git", "clone", "-q", str(origin), str(again)], check=True)
    base = draft_retry.branch_base(lambda *args: _git(again, *args), branch)
    assert base == f"origin/{branch}"
    _git(again, "checkout", "-qb", branch, base)
    old = _git(again, "rev-parse", "HEAD")
    # The delivery rebases onto main and replaces the branch with a lease.
    _git(again, "-c", "user.name=t", "-c", "user.email=t@t", "rebase", "-q", "origin/main")
    _git(again, "push", "-q", f"--force-with-lease=refs/heads/{branch}:{old}", "origin", branch)

    _git(again, "fetch", "-q", "origin")
    _git(again, "merge-base", "--is-ancestor", "origin/main", f"origin/{branch}")  # mergeable: main below it
    assert "the old branch's work" in _git(again, "log", "--format=%s", f"origin/{branch}")
