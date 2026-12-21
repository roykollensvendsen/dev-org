"""Every outcome of sending a conflicted pull request back to its engine (issue #2374)."""

from __future__ import annotations

from dataclasses import dataclass, field

from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL
from dev_org.gateway.github_sent_back import CONFLICT_MARK, SEND_BACK_LIMIT, ConflictReturnMixin

HEAD = "abc123"


@dataclass
class _GitHub(ConflictReturnMixin):
    """A GitHub with one open pull request #7 and the comments already on it."""

    branch: str = "devorg/42-fix-thing"
    earlier: list[str] = field(default_factory=list)
    labels_on_pr: list[str] = field(default_factory=list)
    comments: list[tuple[str, str]] = field(default_factory=list)
    labels: list[tuple[str, str]] = field(default_factory=list)

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": 7, "branch": self.branch, "head_sha": HEAD, "labels": self.labels_on_pr}]

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return list(self.earlier)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


def _mark(head: str) -> str:
    return f"{CONFLICT_MARK}{head} -->"


def test_a_fresh_conflict_is_sent_back_and_the_issue_goes_to_ready() -> None:
    github = _GitHub()
    assert github.return_to_engine(pr="7", hunks=["a.py: <<<<<<<"]) is True
    assert github.comments[0][0] == "7"
    assert _mark(HEAD) in github.comments[0][1]
    assert github.labels == [("GH-42", READY_LABEL)]


def test_a_pull_request_already_sent_back_on_this_head_is_left_alone() -> None:
    github = _GitHub(earlier=[_mark(HEAD)])
    assert github.return_to_engine(pr="7", hunks=[]) is True
    assert github.comments == []
    assert github.labels == []


def test_a_pull_request_past_its_limit_waits_for_a_person() -> None:
    github = _GitHub(earlier=[_mark(f"dead{n}") for n in range(SEND_BACK_LIMIT)])
    assert github.return_to_engine(pr="7", hunks=[]) is False
    assert len(github.comments) == 1
    assert github.labels == [("7", NEEDS_HUMAN_LABEL), ("GH-42", NEEDS_HUMAN_LABEL)]


def test_a_pull_request_without_a_delivery_branch_is_refused() -> None:
    github = _GitHub(branch="feature/no-issue")
    assert github.return_to_engine(pr="7", hunks=[]) is False
    assert github.comments == []
    assert github.labels == []


def test_a_pull_request_that_already_waits_for_a_person_is_refused() -> None:
    github = _GitHub(labels_on_pr=[NEEDS_HUMAN_LABEL])
    assert github.return_to_engine(pr="7", hunks=[]) is False
    assert github.labels == []


def test_an_unknown_pull_request_is_refused() -> None:
    assert _GitHub().return_to_engine(pr="8", hunks=[]) is False
