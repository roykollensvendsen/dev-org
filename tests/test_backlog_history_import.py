"""The whole GitHub issue history is copied into dev-org's store (issue #4288, epic #4283).

``dev-org backlog import`` without a file reads every issue, closed ones too,
with its comments, and saves each as a stored task with its history. These
tests run the real command and the core import against a GitHub stand-in
that answers in the shape the adapter's mixin gives, and an in-memory store.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from dev_org import board_wiring, cli, hub_repo
from dev_org.commands import durable_store
from dev_org.core.backlog_fallback import stored_board
from dev_org.core.backlog_graph.graph import BacklogGraph
from dev_org.core.backlog_import import Pacer, Trust, import_history
from dev_org.gateway.github.issue_history import GitHubIssueHistoryMixin, history_comment, history_row
from dev_org.state import InMemoryStore
from dev_org.state.models import BacklogTask

DAY = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
OWNER = "roykollensvendsen"
REPO = f"{OWNER}/dev-org"
READY_BODY = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n## Depends on\n\n- nothing\n"


def _issue(number: int, *, closed: bool = False, author: str = OWNER, comments: int = 0) -> dict[str, Any]:
    """One issue row as GitHub's list gives it."""
    return {
        "number": number,
        "title": f"Issue {number}",
        "body": READY_BODY,
        "state": "closed" if closed else "open",
        "state_reason": "completed" if closed else None,
        "labels": [{"name": "ready"}, {"name": "type:delivery"}],
        "user": {"login": author},
        "created_at": f"2026-01-{number:02d}T10:00:00Z",
        "updated_at": f"2026-02-{number:02d}T10:00:00Z",
        "closed_at": f"2026-03-{number:02d}T10:00:00Z" if closed else None,
        "comments": comments,
    }


def _comment(number: int, index: int, author: str) -> dict[str, Any]:
    """One comment row as GitHub gives it."""
    return {
        "id": number * 100 + index,
        "user": {"login": author},
        "created_at": "2026-02-01T09:00:00Z",
        "body": f"comment {index} on {number}",
    }


class FakeGitHub(GitHubIssueHistoryMixin):
    """The real mixin over canned GitHub answers, counting every call made."""

    repo = REPO

    def __init__(self, issues: list[dict[str, Any]], comments: dict[int, list[dict[str, Any]]]) -> None:
        self.issues = issues
        self.comments = comments
        self.left = 5000
        self.calls: list[str] = []
        self.fail_comments_of: set[int] = set()
        self.stop_at: int | None = None
        self.reviews: dict[int, list[dict[str, Any]]] = {}

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        self.calls.append(path)
        return {"resources": {"core": {"remaining": self.left, "reset": 1000.0}}}

    def _api_list(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        del method, body
        self.calls.append(path)
        page = int(path.rsplit("page=", 1)[1])
        return self.issues[(page - 1) * 100 : page * 100]

    def _api_pages(self, path: str) -> list[dict[str, Any]]:
        self.calls.append(path)
        if "/pulls/" in path:
            return self.reviews.get(int(path.split("/pulls/")[1].split("/", maxsplit=1)[0]), [])
        number = int(path.split("/issues/")[1].split("/", maxsplit=1)[0])
        if number == self.stop_at:
            raise KeyboardInterrupt
        if number in self.fail_comments_of:
            message = "GitHub answered 502"
            raise RuntimeError(message)
        return self.comments.get(number, [])


def _history(stranger: str = "someone-else") -> FakeGitHub:
    """Three issues: an open one, a closed one with two comments, and a stranger's open one."""
    issues = [_issue(1), _issue(2, closed=True, comments=2), _issue(3, author=stranger, comments=1)]
    pull = {**_issue(4), "pull_request": {"url": "x"}}
    comments = {
        2: [_comment(2, 1, OWNER), _comment(2, 2, stranger)],
        3: [_comment(3, 1, "dev-org-app[bot]")],
    }
    return FakeGitHub([*issues, pull], comments)


def _import(source: FakeGitHub, store: InMemoryStore) -> Any:
    return import_history(
        source, store, trust=Trust(owner=OWNER), pacer=Pacer(source, sleep=lambda _s: None), at=DAY
    )


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeGitHub, InMemoryStore]:
    """The command's GitHub adapter and store, in place of the real ones."""
    source, store = _history(), InMemoryStore()
    monkeypatch.setattr(hub_repo, "hub_repository", lambda: REPO)
    monkeypatch.setattr(board_wiring, "delivery_board", lambda _repo: source)
    monkeypatch.setattr(durable_store, "open_store", lambda **_: store)
    return source, store


def test_the_import_copies_every_issue_with_text_comments_labels_dates_authors_and_ending(
    wired: tuple[FakeGitHub, InMemoryStore], capsys: pytest.CaptureFixture[str]
) -> None:
    """Through the real command, every issue but the pull request is stored with its whole history."""
    _source, store = wired
    assert cli.main(["backlog", "import"]) == 0
    assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-1", "t-GH-2", "t-GH-3"]
    closed = store.get_backlog_task("t-GH-2")
    assert closed is not None
    assert closed.history is not None
    assert (closed.status, closed.text, closed.labels) == ("closed", READY_BODY, ["ready", "type:delivery"])
    assert (closed.history.author, closed.history.ended) == (OWNER, "completed")
    assert (closed.history.created_at, closed.history.closed_at) == (
        "2026-01-02T10:00:00Z",
        "2026-03-02T10:00:00Z",
    )
    assert [(c.author, c.text) for c in closed.history.comments] == [
        (OWNER, "comment 1 on 2"),
        ("someone-else", "comment 2 on 2"),
    ]
    assert "nothing is missing" in capsys.readouterr().out


def test_a_stopped_run_goes_on_where_it_was_and_saves_nothing_twice() -> None:
    """A run stopped at issue 3 is run again: only issue 3 is read and saved, one change row each."""
    source, store = _history(), InMemoryStore()

    source.stop_at = 3
    with pytest.raises(KeyboardInterrupt):
        _import(source, store)
    assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-1", "t-GH-2"]

    again = _history()
    report = _import(again, store)
    assert not report.missing
    assert (report.saved, report.passed_by) == (1, 2)
    assert [call for call in again.calls if "/comments" in call] == [f"/repos/{REPO}/issues/3/comments"]
    assert [change.task_id for change in store.backlog_changes()] == ["t-GH-1", "t-GH-2", "t-GH-3"]
    assert _import(_history(), store).saved == 0
    assert len(store.backlog_changes()) == 3


def test_the_report_counts_both_sides_and_names_each_missing_issue() -> None:
    """An issue whose comments cannot be read is missing; the counts of both sides show it."""
    source, store = _history(), InMemoryStore()
    source.fail_comments_of = {2}
    report = _import(source, store)
    assert (report.tracker_issues, report.tracker_comments) == (3, 3)
    assert (report.stored_issues, report.stored_comments) == (2, 1)
    assert report.missing == (2,)
    assert report.lines()[-1] == "missing 1: #2; run the import again to go on"


def test_the_import_waits_for_the_call_limit_to_refill_when_it_is_near() -> None:
    """With few calls left, the pacer sleeps until GitHub's window refills, before the next call."""
    source = _history()
    source.left = 10
    slept: list[float] = []
    pacer = Pacer(source, floor=100, every=1, sleep=slept.append, clock=lambda: 940.0)
    import_history(source, InMemoryStore(), trust=Trust(owner=OWNER), pacer=pacer, at=DAY)
    assert slept
    assert set(slept) == {61.0}
    assert pacer.waited == 61.0 * len(slept)


def test_text_by_anyone_but_the_owner_or_dev_org_is_marked_untrusted() -> None:
    """The stranger's issue and comment are untrusted; the owner's and dev-org's are not."""
    store = InMemoryStore()
    _import(_history(), store)
    mine, theirs = store.get_backlog_task("t-GH-2"), store.get_backlog_task("t-GH-3")
    assert mine is not None
    assert mine.history is not None
    assert theirs is not None
    assert theirs.history is not None
    assert not mine.history.text_untrusted
    assert [c.untrusted for c in mine.history.comments] == [False, True]
    assert theirs.history.text_untrusted
    assert [c.untrusted for c in theirs.history.comments] == [False]


def test_a_closed_issue_is_history_and_never_offered_as_work() -> None:
    """When the look picks from the stored tasks, the closed issue and the stranger's are not offered."""
    store = InMemoryStore()
    _import(_history(), store)
    graph = BacklogGraph.read(store)
    assert "t-GH-2" in graph.history()
    assert "t-GH-2" not in graph.ready()
    offered = stored_board(lambda: (BacklogGraph.read(store), 0.0), "GitHub is down", lambda *_: None)
    assert [issue.external_id for issue in offered] == ["1", "3"]
    assert [issue.external_id for issue in offered if not issue.in_inbox] == ["1"]


def test_the_fill_at_each_look_keeps_the_copied_history() -> None:
    """A later save of the open issue without history, as the fill makes, keeps the copy."""
    store = InMemoryStore()
    _import(_history(), store)
    plain = BacklogTask(id="t-GH-1", title="Issue 1, renamed", author="github", tracker_numbers={"github": 1})
    store.save_backlog_task(plain, by="github", at=DAY)
    kept = store.get_backlog_task("t-GH-1")
    assert kept is not None
    assert kept.history is not None
    assert kept.title == "Issue 1, renamed"


def test_the_github_rows_are_turned_into_the_import_shape() -> None:
    """The mixin's row and comment shapes carry what the core reads."""
    row = history_row({**_issue(5, closed=True), "pull_request": {"url": "x"}})
    assert (row["kind"], row["author"], row["state_reason"], row["comments"]) == (
        "pull_request",
        OWNER,
        "completed",
        0,
    )
    assert history_comment(_comment(5, 1, OWNER))["author"] == OWNER
