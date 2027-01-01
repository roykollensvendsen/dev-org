"""A count from a board the voice cannot read is unknown, never zero (VOICE-R13, issue #6190).

The operator often hears an answer away from a screen. With the board
unreachable, every count only the board knows is ``null`` in the fields
and "I do not know" in the ``say``; "nothing needs you" would tell a lost
board as a quiet one (BOX-R6). With the board readable and the count truly
0, the ``say`` says so in words. The log's side is in
``test_voice_unknown_not_zero.py``.

Each look tool is called as the bridge calls it: through the plug-in.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
from typing import Any

import pytest

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.plugin import VoicePlugin

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"

#: One path into an answer's fields.
Path = tuple[str | int, ...]

#: The board, lost three minutes before the story's clock.
BOARD_DOWN = {
    "sources": {
        "board": {
            "state": "unreachable",
            "since": "2026-12-02T08:28:00Z",
            "why": "connection refused",
            "why_spoken": "the connection has been refused",
        }
    }
}

#: Each look call, and the paths in its fields to counts only the board
#: knows; a call whose fields hold no such count is still checked for its words.
BOARD_COUNTS: dict[str, tuple[str, tuple[object, ...], tuple[Path, ...]]] = {
    "status": (
        "status",
        (),
        (
            ("needs_you_count",),
            ("open_count",),
            ("checking", "count"),
            ("next", "ready"),
            ("next", "waiting"),
            ("needs_you", "count"),
        ),
    ),
    "whats_new": ("whats_new", (), (("count",), ("needs_you_count",))),
    "needs_me": ("needs_me", (), (("count",),)),
    "needs_me_issue": ("needs_me", (13,), (("count",),)),
    "delivery": ("delivery", (13,), (("rows", "ready"),)),
    "next": (
        "next_issue",
        (),
        (
            ("pick",),
            ("ready_count",),
            ("tied_count",),
            ("counts", "checking"),
            ("counts", "ready"),
            ("counts", "waiting"),
            ("counts", "needs_you"),
        ),
    ),
    "recap_today": ("recap", (), (("needs_you_count",), ("ready_count",))),
    "recap_night": ("recap", ("night",), (("needs_you_count",), ("ready_count",))),
}

#: Words that would tell a lost board as a quiet one.
SPOKEN_ZERO = re.compile(
    r"\b0\b|\bzero\b|[Nn]othing (needs you|is next|is new)|does not need you|no issue is ready"
)


@pytest.fixture
def board_down(tmp_path: pathlib.Path) -> pathlib.Path:
    """A copy of the reference story with a variant whose board cannot be read."""
    fixture = tmp_path / "shop"
    shutil.copytree(FIXTURE, fixture)
    (fixture / "variants" / "board-down.json").write_text(json.dumps(BOARD_DOWN))
    return fixture


def _answer(
    fixture: pathlib.Path, state: pathlib.Path, variant: str | None, call: tuple[str, tuple[object, ...]]
) -> dict[str, Any]:
    """One look answer, with its ``say``, as the plug-in hands it to the bridge."""
    method, args = call
    service = LookService(fixture_dir=fixture, variant=variant, state_dir=state)
    answer: dict[str, Any] = getattr(VoicePlugin(service), method)(*args)
    return answer


def _at(data: dict[str, Any], path: Path) -> object:
    """The value at one path of an answer's fields."""
    value: Any = data
    for step in path:
        value = value[step]
    return value


@pytest.mark.parametrize("call", sorted(BOARD_COUNTS))
def test_a_lost_board_leaves_every_board_count_null(
    board_down: pathlib.Path, tmp_path: pathlib.Path, call: str
) -> None:
    """Board unreachable: each count only the board knows is null in the fields, never 0."""
    method, args, paths = BOARD_COUNTS[call]
    answer = _answer(board_down, tmp_path / "state", "board-down", (method, args))
    assert answer["outcome"] == "unreachable"
    assert answer["reason"] == "board"
    for path in paths:
        assert _at(answer["data"], path) is None, (call, path)


@pytest.mark.parametrize("call", sorted(BOARD_COUNTS))
def test_a_lost_board_is_spoken_as_i_do_not_know(
    board_down: pathlib.Path, tmp_path: pathlib.Path, call: str
) -> None:
    """Board unreachable: each ``say`` names the lost board, holds "I do not know", and no spoken zero."""
    method, args, _paths = BOARD_COUNTS[call]
    say = _answer(board_down, tmp_path / "state", "board-down", (method, args))["say"]
    assert "I cannot read the board" in say, say
    assert "I do not know" in say, say
    assert SPOKEN_ZERO.search(say) is None, say
    assert "None" not in say, say


#: With the board readable: each look call, the variant, its zero board counts, and its words for them.
READABLE_ZEROS: dict[str, tuple[str, tuple[object, ...], str | None, tuple[Path, ...], str]] = {
    "status": (
        "status",
        (),
        "empty",
        (("needs_you_count",), ("open_count",), ("checking", "count"), ("next", "ready")),
        "nothing needs you",
    ),
    "whats_new": ("whats_new", (), "empty", (("needs_you_count",),), "nothing needs you"),
    "needs_me": ("needs_me", (), "empty", (("count",),), "Nothing needs you."),
    "needs_me_issue": ("needs_me", (13,), None, (("count",),), "does not need you"),
    "next": ("next_issue", (), "empty", (("ready_count",), ("counts", "ready")), "no issue is ready"),
    "recap_today": ("recap", (), "empty", (("needs_you_count",), ("ready_count",)), "no issue is ready"),
    "recap_night": ("recap", ("night",), "empty", (("needs_you_count",),), "nothing needs you"),
}


@pytest.mark.parametrize("call", sorted(READABLE_ZEROS))
def test_a_readable_board_says_a_true_zero_in_words(tmp_path: pathlib.Path, call: str) -> None:
    """Board readable: a board count that really is 0 is 0, and the ``say`` says so in words, not "0"."""
    method, args, variant, paths, words = READABLE_ZEROS[call]
    answer = _answer(FIXTURE, tmp_path / "state", variant, (method, args))
    assert answer["sources"]["board"] == "ok"
    for path in paths:
        assert _at(answer["data"], path) == 0, (call, path)
    assert words in answer["say"], answer["say"]
    assert "I do not know" not in answer["say"], answer["say"]
    assert re.search(r"\b0\b", answer["say"]) is None, answer["say"]
