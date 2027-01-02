"""``dev-org show <issue>`` reads the issue from dev-org's own backlog while GitHub cannot be read (issue #4743)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import show as show_command
from dev_org.entries.commands.status import show_gather
from dev_org.foundation.state import InMemoryStore
from dev_org.foundation.state.models import BacklogTask, IssueHistory

if TYPE_CHECKING:
    import pytest

#: When the graph was last filled in the story.
FILLED = datetime(2026, 12, 27, 18, 30, tzinfo=UTC)


def _refuse(_repo: str, _number: str) -> object:
    message = "GitHub refused the read"
    raise ConnectionError(message)


def _task(number: int, *, status: str = "open", dependencies: tuple[str, ...] = ()) -> BacklogTask:
    history = IssueHistory(author="owner", created_at="2026-12-20", closed_at="2026-12-26", ended="completed")
    return BacklogTask(
        id=f"t-GH-{number}",
        title=f"Issue {number}",
        author="owner",
        status=status,
        dependencies=list(dependencies),
        tracker_numbers={"github": number},
        history=history if status == "closed" else None,
    )


def _graph() -> InMemoryStore:
    store = InMemoryStore()
    store.save_backlog_task(_task(40, status="closed"), by="github", at=FILLED)
    store.save_backlog_task(_task(41), by="github", at=FILLED)
    depends = ("t-GH-40", "t-GH-41", "t-GH-9")
    store.save_backlog_task(_task(42, dependencies=depends), by="github", at=FILLED)
    return store


def _offline(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore | None) -> None:
    """GitHub refuses every read, and the stored backlog is ``store``."""
    monkeypatch.setattr(show_gather, "_read_one_issue", _refuse)
    monkeypatch.setattr(show_command, "_backlog_store", lambda: store)


def _shown(capsys: pytest.CaptureFixture[str], number: str) -> tuple[int, list[str], str]:
    code = cli.main(["show", number])
    printed = capsys.readouterr()
    return code, printed.out.splitlines(), printed.err


def test_an_issue_shows_its_title_state_and_dependencies_from_the_backlog_while_github_refuses(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: title, state and each dependency with its own state come from the backlog."""
    _offline(monkeypatch, _graph())
    code, lines, _err = _shown(capsys, "42")
    assert code == 0
    assert lines[0] == "#42 Issue 42"
    assert "state      open" in lines
    assert "depends on #40 (closed), #41 (open), t-GH-9 (not known)" in lines


def test_a_closed_issue_says_how_it_was_closed_and_that_it_depends_on_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _offline(monkeypatch, _graph())
    _code, lines, _err = _shown(capsys, "40")
    assert "state      closed as completed" in lines
    assert "depends on nothing" in lines


def test_the_read_line_says_the_board_could_not_be_read_and_names_the_backlog(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: the copy is never shown as fresh."""
    _offline(monkeypatch, _graph())
    _code, lines, _err = _shown(capsys, "42")
    read = lines[1]
    assert read.startswith("the board could not be read")
    assert "backlog graph" in read
    assert FILLED.isoformat() in read


def test_an_issue_the_backlog_does_not_hold_reads_as_not_known(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: never closed or empty, but could not be read (CLI-R8)."""
    _offline(monkeypatch, _graph())
    code, lines, err = _shown(capsys, "43")
    assert code == 3
    assert lines == []
    assert "error: issue #43 could not be read" in err
    assert "the backlog graph does not hold it" in err
    assert "closed" not in err


def test_an_unreachable_backlog_also_reads_as_could_not_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _offline(monkeypatch, None)
    code, lines, err = _shown(capsys, "42")
    assert code == 3
    assert lines == []
    assert "the backlog graph cannot be read either" in err
