"""An issue's expected files never claim a whole folder (issue #5405).

On 28.12 issue #5203 named ``tests/`` among its expected files, and while it
was in flight every ready issue that named a test file was skipped. These
tests pin both halves of the fix: ``issue-check`` refuses a folder entry, and
the selection's in-flight skip names the issue and the file it shares.
"""

from __future__ import annotations

import argparse

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands import issue_check
from dev_org.model.board.board import BoardIssue, pick
from dev_org.model.board.board_files import held_files, holder_of

BODY = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.

## Expected files

{files}

## Depends on

- nothing
"""


def _args(path: str) -> argparse.Namespace:
    """The namespace ``issue-check --file <path>`` hands its handler."""
    return argparse.Namespace(repo="local:x", path=path, scan_all=False, json=False, issue=None)


def test_issue_check_refuses_a_folder_and_asks_for_the_files(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs").mkdir()
    body_file = tmp_path / "body.md"
    body_file.write_text(BODY.format(files="- tests/\n- docs\n- shop/money.py"), encoding="utf-8")
    code = issue_check.issue_check(_args(str(body_file)))
    out = capsys.readouterr().out
    assert code == 1
    assert "expected file tests/ is a folder; list the files it changes instead" in out
    assert "expected file docs is a folder" in out
    assert "shop/money.py" not in out


def test_issue_check_accepts_plain_files(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    body_file = tmp_path / "body.md"
    body_file.write_text(BODY.format(files="- shop/money.py"), encoding="utf-8")
    assert issue_check.issue_check(_args(str(body_file))) == 0
    assert "follows the grammar" in capsys.readouterr().out


def _issue(number: str, files: str) -> BoardIssue:
    """A ready delivery whose body names ``files`` as its expected files."""
    return BoardIssue(
        external_id=number,
        title=f"Delivery {number}",
        labels=frozenset({"type:delivery", "prio:2", "ready"}),
        body=BODY.format(files=files),
        ready_by_operator=True,
    )


def test_in_flight_skip_names_the_issue_and_the_shared_file() -> None:
    running = held_files(frozenset({"tests/"}), holder="5203")
    candidate = _issue("5403", "- tests/test_board.py")
    skips: list[tuple[str, str]] = []
    chosen = pick(
        [candidate],
        running_files=[running],
        on_skip=lambda issue, reason: skips.append((issue.external_id, reason)),
    )
    assert chosen is None
    assert skips == [
        (
            "5403",
            "its expected files overlap a delivery in flight: #5203 holds tests/test_board.py",
        )
    ]


def test_held_files_stay_a_plain_file_set_that_knows_its_holder() -> None:
    held = held_files(frozenset({"a.py"}), holder="7")
    assert holder_of(held) == "7"
    assert held == frozenset({"a.py"})
    assert holder_of(frozenset({"a.py"})) == ""


def test_the_loop_journal_names_the_issue_in_flight_and_the_shared_file() -> None:
    in_flight = _issue("5203", "- tests/")
    waiting = _issue("5403", "- tests/test_board.py")
    free = _issue("5410", "- src/free.py")
    events: list[tuple[str, dict[str, object]]] = []
    nested: list[str] = []

    def deliver(chosen: BoardIssue) -> str:
        # While #5203 is still in flight, the loop looks once more.
        if chosen.external_id == "5203":
            again = loop.run_once()
            nested.append(again.external_id if again else "")
        return f"PR-{chosen.external_id}"

    loop = BoardLoop(
        fetch=lambda: [in_flight, waiting, free],
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    first = loop.run_once()
    assert first is not None
    assert first.external_id == "5203"
    assert nested == ["5410"]
    reasons = [p["reason"] for kind, p in events if kind == "loop.skipped" and p["external_id"] == "5403"]
    assert "its expected files overlap a delivery in flight: #5203 holds tests/test_board.py" in reasons
