"""An issue whose work is already on main stops being picked (issue #1801)."""

from __future__ import annotations

from dev_org.commands import work
from dev_org.commands.already_on_main import already_on_main
from dev_org.core.already_on_main import AlreadyOnMain, MergedWork
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github.already_on_main import GitHubAlreadyOnMainMixin

_422 = "GitHub 422: No commits between main and devorg/1586-the-log-page"
_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/log/page.py\n- tests/test_log_page.py\n\n"
    "## Depends on\n\n- nothing\n"
)


class _Board:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []

    def comment(self, external_id: str, body: str) -> None:
        self.calls.append(("comment", external_id, body))

    def remove_label(self, external_id: str, label: str) -> None:
        self.calls.append(("remove_label", external_id, label))

    def close_as_duplicate(self, external_id: str, of_issue: int) -> None:
        self.calls.append(("close", external_id, of_issue))


_NOTE = "The work is already on main in commit 3f2a9c1; nothing to change."
_ENDED = f"{_422}. {_NOTE}"


def test_an_issue_whose_work_is_on_main_stops_being_picked() -> None:
    board = _Board()
    merged = [
        MergedWork(1500, 1501, frozenset({"src/dev_org/other.py"})),
        MergedWork(1652, 1660, frozenset({"src/dev_org/log/page.py", "tests/test_log_page.py"})),
    ]
    issue = BoardIssue(
        "GH-1586", "The log page", labels=frozenset({"ready", "type:delivery", "prio:2"}), body=_BODY
    )
    delivered: list[str] = []

    def deliver(chosen: BoardIssue) -> object:
        delivered.append(chosen.external_id)
        raise RuntimeError(_ENDED)

    loop = BoardLoop(fetch=lambda: [issue], deliver=deliver)
    loop.already_on_main = AlreadyOnMain(board, merged)

    loop.run_once()
    loop.run_once()

    # Picked once; the end on the 422 with the engine's note stops it.
    assert delivered == ["GH-1586"]
    assert [call[0] for call in board.calls] == ["comment", "remove_label", "close"]
    body = str(board.calls[0][2])
    assert "No commits between" in body
    assert "3f2a9c1" in body
    assert "issue #1652" in body
    assert board.calls[1][2] == "ready"
    assert board.calls[2][2] == 1652


def test_two_no_commit_ends_in_a_row_are_enough_without_the_note() -> None:
    board = _Board()
    stop = AlreadyOnMain(board)
    assert stop.consider("GH-1586", _422, _422, ()) is None
    verdict = stop.consider("GH-1586", _422, _422, ())
    assert verdict is not None
    assert verdict.commit is None
    assert verdict.duplicate is None
    assert [call[0] for call in board.calls] == ["comment", "remove_label"]


def test_the_engines_note_is_enough_on_the_first_end() -> None:
    board = _Board()
    stop = AlreadyOnMain(board)
    verdict = stop.consider("GH-1550", _422, _NOTE, frozenset())
    assert verdict is not None
    assert verdict.commit == "3f2a9c1"
    assert "3f2a9c1" in verdict.comment()
    assert [call[0] for call in board.calls] == ["comment", "remove_label"]


def test_a_different_failure_breaks_the_streak() -> None:
    board = _Board()
    stop = AlreadyOnMain(board)
    assert stop.consider("GH-1", _422, "", ()) is None
    assert stop.consider("GH-1", "timeout", "", ()) is None
    assert stop.consider("GH-1", _422, "", ()) is None
    assert board.calls == []


class _GitHub:
    """A double of the GitHub adapter's transport, recording its calls."""

    repo = "o/r"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []

    def _api(self, method: str, path: str, *, body: object = None) -> object:
        self.calls.append((method, path, body))
        return {}

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.calls.append(("comment", external_id, body))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.calls.append(("remove_label", external_id, label))

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[object]:
        self.calls.append((method, path, body))
        if path.startswith("/repos/o/r/pulls?"):
            return [
                {"number": 1660, "merged_at": "2026-12-18", "body": "Closes #1652"},
                {"number": 1661, "merged_at": None, "body": "Closes #1653"},
            ]
        return [{"filename": "src/dev_org/log/page.py"}]


def test_the_running_loop_wires_the_stop_to_github() -> None:
    assert "already_on_main" in work.wire_steps.__code__.co_names
    assert issubclass(GitHubAdapter, GitHubAlreadyOnMainMixin)
    github = type("G", (_GitHub, GitHubAlreadyOnMainMixin), {})()
    stop = already_on_main(github)
    verdict = stop.consider("GH-1586", _422, _NOTE, ["src/dev_org/log/page.py"])
    assert verdict is not None
    assert verdict.duplicate is not None
    assert verdict.duplicate.issue == 1652
    closed = {"state": "closed", "state_reason": "duplicate"}
    assert ("PATCH", "/repos/o/r/issues/1586", closed) in github.calls
