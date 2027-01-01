"""``status`` prints its five sections, each with its count, also 0 (CLI-R11, CLI-R12, issue #6517).

An empty section that dropped out of the page would look the same as one
that could not be read, so every head stands on every page. What waits on
the operator comes last, after one blank line. Each test runs the command
through the parser; only the board, the durable log and the clock are held.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from dev_org import cli
from dev_org.entries.commands import status as status_module
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import loop_control

#: The moment every page is read: 2026-12-02, 09:31 UTC, well after local midnight.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()

#: The section heads in the order CLI-R11 fixes.
HEADS = ("RUNNING", "CHECKING", "NEXT", "TODAY", "NEEDS YOU")

HEAD = re.compile(r"^(RUNNING|CHECKING|NEXT|TODAY|NEEDS YOU) ")

BODY_FILES = "## Expected files\n\n- src/shop/cart.py\n"


def _issue(number: str, *labels: str, pr: bool = False) -> BoardIssue:
    """One open issue with its list of files."""
    return BoardIssue(
        external_id=number,
        title=f"Issue {number} of the full board",
        labels=frozenset(labels),
        has_open_pr=pr,
        body=BODY_FILES,
        dependencies={},
    )


def _attempt(status: str, *, started: int, ended: int | None = None) -> SimpleNamespace:
    """An attempt that started (and perhaps ended) the given minutes before now."""
    return SimpleNamespace(
        status=status,
        started_at=NOW - timedelta(minutes=started),
        ended_at=None if ended is None else NOW - timedelta(minutes=ended),
    )


#: A board with work in every section: two running, one checking, two ready
#: and two waiting (one of them failed today), two done today, and three items
#: for the operator (one of them a split that ended partial today).
FULL_BOARD = [
    _issue("20", "type:epic"),
    _issue("21", "ready"),
    _issue("22", "ready"),
    _issue("23", "ready", pr=True),
    _issue("24", "ready"),
    _issue("25", "ready"),
    _issue("26", "ready"),
    _issue("27"),
    _issue("28", "ready"),
    _issue("29", "ready"),
    _issue("30", "partial"),
    _issue("31", "needs:human"),
    _issue("32", "ready"),
]

FULL_ATTEMPTS = {
    "21": _attempt("running", started=5),
    "22": _attempt("running", started=20),
    "23": _attempt("completed", started=90, ended=30),
    "26": _attempt("failed", started=80, ended=40),
    "28": _attempt("completed", started=70, ended=50),
    "29": _attempt("completed", started=60, ended=45),
    "30": _attempt("completed", started=100, ended=35),
    "32": _attempt("interrupted", started=120, ended=110),
}


@pytest.fixture(autouse=True)
def held_world(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty board and log at a fixed moment, with the loop running."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))


@pytest.fixture
def full_board(monkeypatch: pytest.MonkeyPatch) -> None:
    """The board with work in every section, and the log's attempts for it."""
    monkeypatch.setattr(status_module, "_board", lambda _repo: list(FULL_BOARD))
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, number: FULL_ATTEMPTS.get(number))


def _status(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines ``dev-org status`` prints; it exits 0."""
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    return capsys.readouterr().out.splitlines()


def _heads(lines: list[str]) -> list[str]:
    """Every section head of the page, in the order it stands."""
    return [line for line in lines if HEAD.match(line)]


def _names(heads: list[str]) -> list[str]:
    """The name each head starts with."""
    return [name for head in heads for name in HEADS if head.startswith(f"{name} ")]


def _needs_you_stands_last(lines: list[str]) -> None:
    """NEEDS YOU is the last head, with exactly one blank line in front of it."""
    at = next(index for index, line in enumerate(lines) if line.startswith("NEEDS YOU "))
    assert _heads(lines)[-1] == lines[at]
    assert lines[at - 1] == ""
    assert lines[at - 2] != ""


def test_an_empty_board_prints_all_five_heads_in_order_with_0(capsys: pytest.CaptureFixture[str]) -> None:
    heads = _heads(_status(capsys))
    assert heads == [
        "RUNNING 0 of 2",
        "CHECKING 0",
        "NEXT 0 ready, 0 waiting",
        "TODAY 0 merged, 0 failed, 0 partial",
        "NEEDS YOU 0",
    ]


@pytest.mark.usefixtures("full_board")
def test_a_full_board_gives_each_head_its_own_count(capsys: pytest.CaptureFixture[str]) -> None:
    heads = _heads(_status(capsys))
    assert _names(heads) == list(HEADS)
    assert heads == [
        "RUNNING 2 of 2",
        "CHECKING 1",
        "NEXT 2 ready, 2 waiting",
        "TODAY 2 merged, 1 failed, 1 partial",
        "NEEDS YOU 3",
    ]


def test_needs_you_is_last_after_one_blank_line_on_an_empty_board(capsys: pytest.CaptureFixture[str]) -> None:
    _needs_you_stands_last(_status(capsys))


@pytest.mark.usefixtures("full_board")
def test_needs_you_is_last_after_one_blank_line_on_a_full_board(capsys: pytest.CaptureFixture[str]) -> None:
    _needs_you_stands_last(_status(capsys))
