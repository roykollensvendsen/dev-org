"""``dev-org show --json`` reads a closed issue from the backlog graph when GitHub refuses (issue #5266)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import board_wiring, cli
from dev_org.backlog import archive, closed_pulls
from dev_org.commands import show as show_command
from dev_org.commands.status import show_gather
from dev_org.state import InMemoryStore
from dev_org.state.models import BacklogTask, IssueHistory

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: When the graph was last filled in the story.
FILLED = datetime(2026, 12, 27, 18, 30, tzinfo=UTC)


class _RefusingGitHub:
    """A GitHub double that refuses every call made to it."""

    def __getattr__(self, name: str) -> object:
        def refuse(*_args: object, **_kwargs: object) -> object:
            message = f"GitHub refused {name}"
            raise ConnectionError(message)

        return refuse


def _closed_task() -> BacklogTask:
    history = IssueHistory(author="owner", created_at="2026-12-20", closed_at="2026-12-26", ended="completed")
    return BacklogTask(
        id="t-GH-42",
        title="Show a closed issue",
        author="owner",
        status="closed",
        labels=["type:slice"],
        tracker_numbers={"github": 42},
        history=history,
    )


def _offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, store: InMemoryStore | None) -> None:
    """GitHub refuses, the kept pull requests live in ``tmp_path``, and the graph is ``store``."""
    monkeypatch.setattr(board_wiring, "show_board", lambda _repo: _RefusingGitHub())
    monkeypatch.setattr(board_wiring, "show_pull_requests", lambda: None)
    monkeypatch.setattr(archive, "archive_dir", lambda: tmp_path)
    monkeypatch.setattr(show_command, "_backlog_store", lambda: store)
    # The durable log answers, so only GitHub is lost here (issue #5999 exits 3 on a lost log).
    monkeypatch.setattr(show_gather, "_store", lambda: store or InMemoryStore())


def _graph() -> InMemoryStore:
    store = InMemoryStore()
    store.save_backlog_task(_closed_task(), by="github", at=FILLED)
    return store


def _shown(capsys: pytest.CaptureFixture[str], number: str) -> tuple[int, dict[str, object]]:
    """The exit code and the issue object printed on stdout."""
    code = cli.main(["show", number, "--json"])
    return code, json.loads(capsys.readouterr().out)


def _refused(capsys: pytest.CaptureFixture[str], number: str) -> tuple[int, str, str]:
    """The exit code, what reached stdout, and the error lines on stderr."""
    code = cli.main(["show", number, "--json"])
    printed = capsys.readouterr()
    return code, printed.out, printed.err


def test_a_closed_issue_shows_its_title_state_and_closing_pull_request_while_github_refuses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: title, state and the closing pull request come without GitHub."""
    _offline(monkeypatch, tmp_path, _graph())
    pull = {"number": 77, "title": "feat: show it", "body": "Closes #42", "updated_at": "2026-12-26"}
    archive.keep(closed_pulls.pull_record(pull, merged=True), tmp_path)
    code, shown = _shown(capsys, "42")
    assert code == 0
    assert (shown["issue"], shown["title"], shown["state"]) == (42, "Show a closed issue", "closed")
    assert shown["closed_as"] == "completed"
    pull_request = shown["pull_request"]
    assert isinstance(pull_request, dict)
    assert pull_request["number"] == 77


def test_the_read_line_names_the_backlog_graph_and_when_it_was_last_filled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: the read line says the graph answered, and since when it holds what it holds."""
    _offline(monkeypatch, tmp_path, _graph())
    _code, shown = _shown(capsys, "42")
    read = str(shown["read"])
    assert "backlog graph" in read
    assert FILLED.isoformat() in read


def test_an_issue_missing_from_the_graph_is_reported_as_could_not_be_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: an issue the graph lacks is an unreachable error, never an empty or absent issue."""
    _offline(monkeypatch, tmp_path, _graph())
    code, out, err = _refused(capsys, "43")
    assert code == 3
    assert out == ""
    assert "error: issue #43 could not be read" in err
    assert "GitHub refused read_issue" in err
    assert "the backlog graph does not hold it" in err


def test_a_graph_that_cannot_be_reached_is_reported_as_could_not_be_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With neither GitHub nor the stored backlog, the issue still reads as could not be read."""
    _offline(monkeypatch, tmp_path, None)
    code, out, err = _refused(capsys, "42")
    assert code == 3
    assert out == ""
    assert "error: issue #42 could not be read" in err
    assert "the backlog graph cannot be read either" in err
