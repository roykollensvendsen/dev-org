"""An issue whose work is already on main stops being picked (issue #1801)."""

from __future__ import annotations

import json
import pathlib
import subprocess
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.github.already_on_main import GitHubAlreadyOnMainMixin
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.board.loop.already_on_main import AlreadyOnMain, MergedWork
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery import DeliveryRunner, make_policy
from dev_org.core.delivery.steps.delivery.engine_report import SCHEMA
from dev_org.entries.commands import work
from dev_org.entries.commands.work.already_on_main import already_on_main
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from dev_org.adapters.gateway.github.client import JSON
    from dev_org.model.contracts.adapter_contracts.board import BoardAdapter
    from dev_org.model.contracts.adapter_contracts.gateway import GitPrAdapter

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


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in ``where``; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


_MOVED = "src/dev_org/moved.py"
_ISSUE_2281 = (
    "## Why\n\nMove it.\n\n## Acceptance criteria\n\n- [ ] Moved.\n\n"
    f"## Expected files\n\n- {_MOVED}\n\n## Depends on\n\n- nothing\n"
)


class _IdleEngine:
    """An engine that finds the work already done, says so, and commits nothing."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        del task, attempt, mandate, budget
        report = pathlib.Path(workspace) / ".devorg" / "report.json"
        report.parent.mkdir(exist_ok=True)
        changed = ["Nothing: the work is already on main."]
        report.write_text(json.dumps({"schema": SCHEMA, "changed": changed}))
        return _git(pathlib.Path(workspace), "rev-parse", "HEAD")

    def session_usage(self) -> object | None:
        return None


class _ClosingGateway:
    """A gateway double that knows which merged PR carried a commit, and closes issues."""

    def __init__(self, carriers: dict[str, str]) -> None:
        self.carriers = carriers
        self.comments: list[tuple[str, str]] = []
        self.updates: list[tuple[str, dict[str, object]]] = []
        self.opened: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": "Move the module", "body": _ISSUE_2281}

    def open_pr(self, **fields: object) -> str:
        self.opened.append(str(fields.get("branch")))
        message = "GitHub 422: No commits between main and the branch"
        raise RuntimeError(message)

    def merged_pr_for_commit(self, sha: str) -> str | None:
        return self.carriers.get(sha)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updates.append((external_id, fields))


@pytest.fixture
def merged_elsewhere(tmp_path: pathlib.Path) -> tuple[pathlib.Path, str]:
    """A repository whose main already holds the move, merged under another issue's PR."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "README.md").write_text("Root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    (tmp_path / "src" / "dev_org").mkdir(parents=True)
    (tmp_path / _MOVED).write_text("MOVED = True\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "refactor: Move the module out of the runner")
    return tmp_path, _git(tmp_path, "rev-parse", "HEAD")


def test_a_delivery_already_merged_under_another_pr_closes_its_issue(
    merged_elsewhere: tuple[pathlib.Path, str],
) -> None:
    workspace, carrier = merged_elsewhere
    gateway = _ClosingGateway({carrier: "2329"})
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=_IdleEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )
    issue = BoardIssue(
        "GH-2281", "Move the module", labels=frozenset({"ready", "type:delivery", "prio:2"}), body=_ISSUE_2281
    )
    loop_events: list[str] = []
    loop = BoardLoop(
        fetch=lambda: [issue],
        deliver=lambda chosen: runner.deliver(external_id=chosen.external_id),
        on_event=lambda kind, _payload: loop_events.append(kind),
    )

    loop.run_once()

    # GitHub was never asked to open a pull request, and no failure was recorded.
    assert gateway.opened == []
    assert "loop.failed" not in loop_events
    assert "loop.delivered" in loop_events
    # The issue is closed with a comment naming the merged pull request that carries the work.
    assert gateway.updates == [("GH-2281", {"state": "closed"})]
    [(issue_id, comment)] = gateway.comments
    assert issue_id == "GH-2281"
    assert "pull request #2329" in comment
    ended = [e for e in events if e.get("event_type") == "delivery.ended"]
    assert len(ended) == 1
    payload = ended[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["step"] == "already_on_main"
    assert "pull request #2329" in str(payload["reason"])


class _Adapter(_ClosingGateway):
    """A fake GitHub adapter: board and Git side in one, as the attempt hands the service."""

    def __init__(self, carriers: dict[str, str]) -> None:
        super().__init__(carriers)
        self.removed: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def find_pr(self, *, branch: str) -> str | None:
        del branch
        return None

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        del base, commit_message
        return branch

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.removed.append((external_id, label))


class _BareAdapter:
    """A board that can read and remove a label, but neither comment, close nor name a pull request."""

    def __init__(self) -> None:
        self.removed: list[tuple[str, str]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": "Move the module", "body": _ISSUE_2281}

    def find_pr(self, *, branch: str) -> str | None:
        del branch
        return None

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.removed.append((external_id, label))


def _deliver_through(workspace: pathlib.Path, gateway: GatewayService) -> dict[str, object]:
    """Deliver GH-2281 through ``gateway``; the payload of its ``delivery.ended``."""
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=_IdleEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )
    runner.deliver(external_id="GH-2281")
    [ended] = [e["payload"] for e in events if e.get("event_type") == "delivery.ended"]
    assert isinstance(ended, dict)
    return ended


def test_the_gateway_service_closes_an_issue_already_on_main(
    merged_elsewhere: tuple[pathlib.Path, str],
) -> None:
    workspace, carrier = merged_elsewhere
    adapter = _Adapter({carrier: "2355"})
    # Built the way the attempt builds it: one GitHub adapter as both board and Git side.
    service = GatewayService(board=adapter, git=adapter, policy=make_policy())

    ended = _deliver_through(workspace, service)

    assert adapter.opened == []
    assert adapter.updates == [("GH-2281", {"state": "closed"})]
    [(issue_id, comment)] = adapter.comments
    assert issue_id == "GH-2281"
    assert "pull request #2355" in comment
    assert "pull request #2355" in str(ended["reason"])
    assert adapter.removed == []


def test_a_gateway_that_cannot_close_says_so_and_unreadies_the_issue(
    merged_elsewhere: tuple[pathlib.Path, str],
) -> None:
    workspace, _carrier = merged_elsewhere
    adapter = _BareAdapter()
    service = GatewayService(
        board=cast("BoardAdapter", adapter), git=cast("GitPrAdapter", adapter), policy=make_policy()
    )

    ended = _deliver_through(workspace, service)

    assert ended["step"] == "already_on_main"
    assert "the issue was not closed" in str(ended["reason"])
    assert "cannot add issue comment" in str(ended["reason"])
    assert "ready label was removed" in str(ended["reason"])
    assert adapter.removed == [("GH-2281", "ready")]


def test_github_names_the_merged_pr_that_carries_a_commit() -> None:
    class _Pulls(GitHubAlreadyOnMainMixin):
        repo = "o/r"

        def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]:
            del body
            assert method == "GET"
            assert path == "/repos/o/r/commits/abc123/pulls?per_page=10"
            return [{"number": 2328, "merged_at": None}, {"number": 2329, "merged_at": "2026-12-20"}]

    assert _Pulls().merged_pr_for_commit("abc123") == "2329"
