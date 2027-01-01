"""Every state is shown as its mark and its word, the same word on every surface.

CLI-R15 says no fact lives only in a mark: a reader who does not see colour,
or a screen reader, needs the word. VOICE-R12 and BOX-R5 say every surface
uses the same word for a state, so one issue never seems to be in two
states. These tests draw one issue in each state in ``status`` and ``show``,
read the voice snapshot, and name the state and the surface that differs.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from dev_org.entries.cli import cli_view
from dev_org.entries.commands.status.gather import _View
from dev_org.entries.commands.status.render import entry_lines
from dev_org.entries.commands.status.show_gather import Facts, Page, Shown
from dev_org.entries.commands.status.show_render import render
from dev_org.entries.voice.look import LookService
from dev_org.model.board.board import BoardIssue

ROOT = Path(__file__).resolve().parents[5]
SHOP = ROOT / "example" / "shop"
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

#: Every state word of the vocabulary, in the order it lists them.
STATES = [entry.state for entry in cli_view.MARKS]

#: The overview's own kinds of a state, each with the vocabulary state it is shown as.
STATUS_KINDS = {
    "running": "running",
    "quiet": "quiet",
    "checking": "checking",
    "failed": "failed",
    "died": "failed",
    "done": "done",
    "ready": "ready",
    "waiting": "waiting",
    "stale": "waiting",
    "question": "needs you",
    "stopped": "needs you",
    "split": "partial",
}

#: The kinds the overview draws in NEEDS YOU, where line two says what is asked.
NEEDS_YOU_KINDS = {"question", "stopped", "split"}


def _word_at_start(text: str) -> str | None:
    """The state word a line starts with, or None when it starts with no state word."""
    body = text.strip()
    for word in sorted(STATES, key=len, reverse=True):
        if body == word or body.startswith((f"{word} ", f"{word}:", f"{word},")):
            return word
    return None


def shown_fault(surface: str, state: str, mark_line: str, word_line: str) -> str | None:
    """What is wrong with how one surface shows a state, or None when its mark and word are both there.

    The mark opens the issue's first line and the word opens the line after it.
    """
    mark = cli_view.mark(state)
    word = cli_view.state_word(state)
    if not mark_line.startswith(f"{mark} "):
        return f"{surface} shows {state!r} without its mark {mark!r}: {mark_line!r}"
    if _word_at_start(word_line) != word:
        return f"{surface} shows {state!r} by its mark alone, not its word {word!r}: {word_line!r}"
    return None


def _issue() -> BoardIssue:
    """One open issue, marked ready and listing its files, that waits on nothing."""
    body = "## Expected files\n\n- src/shop/cart.py\n"
    return BoardIssue(
        external_id="16", title="Orders can be exported", labels=frozenset({"ready"}), body=body
    )


def status_lines(kind: str) -> list[str]:
    """One issue in one kind of state, as ``status`` draws it in its block."""
    view = _View(now=NOW, width=80, ascii_marks=False)
    return entry_lines((_issue(), None, kind), view, needs_you=kind in NEEDS_YOU_KINDS)


def show_lines(state: str) -> tuple[str, str]:
    """One issue in one state, as ``show`` draws it: its title line and its ``state`` row."""
    page = Page(now=NOW, width=80, ascii_marks=False)
    lines = render(Shown(issue=_issue(), facts=Facts(), state=state, page=page))
    row = next(line for line in lines if line.startswith("state "))
    return lines[0], row.removeprefix("state").strip()


def _voice_issues(shop: Path, variant: str | None = None) -> list[dict[str, Any]]:
    """Every issue object the voice status answer carries, with its state and line two."""
    data = LookService(fixture_dir=shop, variant=variant).call("devorg_status", {})["data"]
    found: list[dict[str, Any]] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            if "state" in value and "line" in value:
                found.append(value)
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    walk(data)
    return found


def _shop_with_a_failed_issue(tmp_path: Path) -> Path:
    """A copy of the example shop whose checking issue has failed, the one state its board lacks."""
    shop = tmp_path / "shop"
    shutil.copytree(SHOP, shop)
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue.get("issue") == 12:
            issue.update({"state": "failed", "since": "2026-12-02T08:28:30Z"})
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")
    return shop


def voice_words(tmp_path: Path) -> dict[str, set[str | None]]:
    """The word the voice snapshot's line two opens with, for each state it holds."""
    issues = [
        *_voice_issues(SHOP),
        *_voice_issues(SHOP, "quiet"),
        *_voice_issues(_shop_with_a_failed_issue(tmp_path)),
    ]
    words: dict[str, set[str | None]] = {}
    for issue in issues:
        words.setdefault(str(issue["state"]), set()).add(_word_at_start(str(issue["line"])))
    return words


@pytest.mark.parametrize("kind", sorted(STATUS_KINDS))
def test_status_shows_every_state_as_its_mark_then_its_word(kind: str) -> None:
    """AC 1: ``status`` opens the issue with the state's mark, and the next line with its word."""
    lines = status_lines(kind)
    assert shown_fault("status", STATUS_KINDS[kind], lines[0], lines[1]) is None


@pytest.mark.parametrize("state", STATES)
def test_show_shows_every_state_as_its_mark_then_its_word(state: str) -> None:
    """AC 1: ``show`` opens the page with the state's mark, and its ``state`` row with its word."""
    title, row = show_lines(state)
    assert shown_fault("show", state, title, row) is None


def test_every_state_has_one_word_in_status_show_and_voice(tmp_path: Path) -> None:
    """AC 2: each state's word is the same in ``status``, ``show`` and the voice snapshot."""
    voice = voice_words(tmp_path)
    differs: list[str] = []
    for state in STATES:
        status = {
            _word_at_start(status_lines(kind)[1]) for kind, shown in STATUS_KINDS.items() if shown == state
        }
        said = {
            "status": status,
            "show": {_word_at_start(show_lines(state)[1])},
            "voice": voice.get(state, {None}),
        }
        differs.extend(
            f"{state!r}: {surface} says {sorted(map(str, words))}, not {state!r}"
            for surface, words in said.items()
            if words != {state}
        )
    assert differs == []


def test_a_state_shown_by_its_mark_alone_fails() -> None:
    """AC 3: a mark with no word after it is refused, and the refusal names the state and the surface."""
    fault = shown_fault(
        "status", "waiting", "… #16 Orders can be exported", "  stale session: left by a restart"
    )
    assert fault is not None
    assert "status" in fault
    assert "'waiting'" in fault
    assert "mark alone" in fault


def test_a_state_shown_by_its_word_alone_fails() -> None:
    """AC 3: a word whose line has no mark is refused, and the refusal names the state and the surface."""
    fault = shown_fault("show", "failed", "#16 Orders can be exported", "failed: checks failed")
    assert fault is not None
    assert "show" in fault
    assert "'failed'" in fault
    assert "without its mark" in fault


def test_a_mark_of_another_state_fails() -> None:
    """AC 3: the partial mark over the needs-you word is two states for one issue, and is refused."""
    mark = cli_view.mark("partial")
    assert shown_fault("status", "needs you", f"{mark} #16 Orders", "needs you: partial") is not None
    assert shown_fault("status", "partial", f"{mark} #16 Orders", "needs you: partial") is not None
