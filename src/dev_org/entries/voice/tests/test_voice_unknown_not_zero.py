"""A fact the voice cannot read is unknown, never zero (VOICE-R13, issue #6107).

With dev-org's log unreachable, every count only the log knows is ``null``
in an answer's fields and "I do not know" in its ``say``; it is never 0,
or a lost log would sound like a quiet day (BOX-R6). With the log readable
and truly empty, the same counts are 0 and the ``say`` says so in words.

Each look tool is called as the bridge calls it: through the plug-in,
which shapes the fields and builds the ``say`` from them.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

import pytest

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.plugin import VoicePlugin

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"

#: One path into an answer's fields.
Path = tuple[str | int, ...]

#: Each look call (the plug-in's method and its arguments), and the paths
#: in its fields to counts only the log knows; a call whose fields hold no
#: such count is still checked for its words.
LOG_COUNTS: dict[str, tuple[str, tuple[object, ...], tuple[Path, ...]]] = {
    "status": (
        "status",
        (),
        (("today", "failed"), ("today", "partial"), ("running", "issues", 0, "failed_attempts")),
    ),
    "whats_new": ("whats_new", (), (("count",),)),
    "needs_me": ("needs_me", (), ()),
    "needs_me_issue": (
        "needs_me",
        (13,),
        (("issue_object", "attempt"), ("issue_object", "failed_attempts")),
    ),
    "delivery": (
        "delivery",
        (13,),
        (("rows", "attempt", "number"), ("rows", "attempt", "failed"), ("rows", "commits")),
    ),
    "next": ("next_issue", (), ()),
    "recap_today": ("recap", (), (("worked_on",), ("failed",), ("by_state",))),
    "recap_night": ("recap", ("night",), (("worked_on",), ("failed",), ("loop_ran",))),
}

#: Words that would tell a lost log as a quiet day.
SPOKEN_ZERO = re.compile(r"\b0\b|\bzero\b|[Nn]othing (failed|is new|happened)|worked on no issue|did nothing")


def _answer(tmp_path: pathlib.Path, variant: str, method: str, args: tuple[object, ...]) -> dict[str, Any]:
    """One look answer, with its ``say``, as the plug-in hands it to the bridge."""
    service = LookService(fixture_dir=FIXTURE, variant=variant, state_dir=tmp_path / "state")
    answer: dict[str, Any] = getattr(VoicePlugin(service), method)(*args)
    return answer


def _at(data: dict[str, Any], path: Path) -> object:
    """The value at one path of an answer's fields."""
    value: Any = data
    for step in path:
        value = value[step]
    return value


@pytest.mark.parametrize("call", sorted(LOG_COUNTS))
def test_a_lost_log_leaves_every_log_count_null(tmp_path: pathlib.Path, call: str) -> None:
    """Log unreachable: each count only the log knows is null in the fields, never 0."""
    method, args, paths = LOG_COUNTS[call]
    answer = _answer(tmp_path, "log-down", method, args)
    assert answer["outcome"] == "unreachable"
    assert answer["reason"] == "log"
    for path in paths:
        assert _at(answer["data"], path) is None, (call, path)


@pytest.mark.parametrize("call", sorted(LOG_COUNTS))
def test_a_lost_log_is_spoken_as_i_do_not_know(tmp_path: pathlib.Path, call: str) -> None:
    """Log unreachable: each ``say`` holds "I do not know" and no spoken zero."""
    method, args, _paths = LOG_COUNTS[call]
    say = _answer(tmp_path, "log-down", method, args)["say"]
    assert say.startswith("I cannot read dev-org's log"), say
    assert "I do not know" in say, say
    assert SPOKEN_ZERO.search(say) is None, say
    assert "None" not in say, say


#: With the log readable and empty: each look call, its zero counts, and its words for them.
EMPTY_COUNTS: dict[str, tuple[str, tuple[object, ...], tuple[Path, ...], str]] = {
    "status": (
        "status",
        (),
        (("today", "failed"), ("today", "partial"), ("today", "merged"), ("running", "count")),
        "Nothing has happened yet in this project.",
    ),
    "whats_new": ("whats_new", (), (("count",), ("needs_you_count",)), "Nothing is new"),
    "needs_me": ("needs_me", (), (("count",),), "Nothing needs you."),
    "next": ("next_issue", (), (("ready_count",), ("counts", "failed")), "Nothing is next"),
    "recap_today": ("recap", (), (("needs_you_count",), ("ready_count",)), "worked on no issue"),
    "recap_night": ("recap", ("night",), (("needs_you_count",),), "did nothing"),
}


@pytest.mark.parametrize("call", sorted(EMPTY_COUNTS))
def test_an_empty_readable_log_counts_zero_in_words(tmp_path: pathlib.Path, call: str) -> None:
    """Log readable and empty: the counts are 0, and the ``say`` says so in words, not "0"."""
    method, args, paths, words = EMPTY_COUNTS[call]
    answer = _answer(tmp_path, "empty", method, args)
    assert answer["sources"]["log"] == "ok"
    assert answer["data"]["unreachable"] == []
    for path in paths:
        assert _at(answer["data"], path) == 0, (call, path)
    assert words in answer["say"], answer["say"]
    assert "I do not know" not in answer["say"]
    assert re.search(r"\b0\b", answer["say"]) is None, answer["say"]


def test_an_empty_readable_log_lists_no_failure_as_an_empty_list(tmp_path: pathlib.Path) -> None:
    """Log readable and empty: the recap's failures are an empty list, a known zero."""
    data = _answer(tmp_path, "empty", "recap", ())["data"]
    assert data["failed"] == []
    assert data["worked_on"] == []
    assert data["loop_ran"] is True
