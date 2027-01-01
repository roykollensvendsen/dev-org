"""A voice overview says its parts in the fixed order of VOICE-R5 (issue #6502).

VOICE-R5: first the answer, then what runs, then counts of the rest by state
word, then what is unknown, and what needs the operator last. Someone
listening while driving hears the answer before what they must do.

Each test builds one ``devorg_status`` answer by hand from fixture data, so no
log of the operator's is read, and finds where each part starts in the ``say``.
"""

from __future__ import annotations

from typing import Any

from dev_org.entries.voice.say import build_say, split_sentences

#: The moment every fixture answer is read at.
READ_AT = "2026-12-02T09:31:00Z"

#: The words each part of VOICE-R5 opens with, in the order the rule sets.
PARTS = {
    "answer": "The loop is running",
    "runs": "Running: ",
    "counts": "Not running: ",
    "unknown": "The board was last read",
    "needs": "Needs you: ",
}


def _data(*, running: bool = True, stale_board: bool = True) -> dict[str, Any]:
    """The fields of one status answer; each part can be left out."""
    runs = [
        {
            "issue": 12,
            "short_name": "login page",
            "since": "2026-12-02T09:01:00Z",
            "seen_at": "2026-12-02T09:29:00Z",
            "state": "running",
        }
    ]
    sources = {"board": {"state": "stale", "read_at": "2026-12-02T09:11:00Z"}} if stale_board else {}
    return {
        "loop": {"state": "running", "since": "2026-12-02T08:00:00Z"},
        "needs_you_count": 1,
        "running": {"count": 1 if running else 0, "issues": runs if running else []},
        "checking": {"count": 1},
        "next": {"ready": 2, "issues": []},
        "sources": sources,
        "open_count": 5,
        "needs_you": {"issues": [{"issue": 15, "short_name": "cart total", "needs": {"kind": "question"}}]},
    }


def _say(data: dict[str, Any]) -> str:
    """The ``say`` the voice tool builds from one status answer's fields."""
    return build_say({"tool": "devorg_status", "read_at": READ_AT, "data": data})


def _starts(say: str, parts: list[str]) -> list[int]:
    """Where each named part starts in the ``say``; each must be there."""
    places = [say.find(PARTS[part]) for part in parts]
    assert all(place >= 0 for place in places), (
        f"a part is missing: {dict(zip(parts, places, strict=True))} in {say!r}"
    )
    return places


def test_voice_r5_overview_says_all_five_parts_in_order() -> None:
    """VOICE-R5: answer, what runs, counts, what is unknown, then the needs last."""
    say = _say(_data())
    parts = list(PARTS)
    places = _starts(say, parts)
    assert places == sorted(places), (
        f"VOICE-R5 order broken: {dict(zip(parts, places, strict=True))} in {say!r}"
    )
    assert places[0] == 0, f"VOICE-R5: the answer is not first: {say!r}"
    assert say.rstrip().endswith("has a question."), f"VOICE-R5: the needs are not last: {say!r}"


def test_voice_r5_missing_parts_keep_order_and_say_no_empty_sentence() -> None:
    """VOICE-R5: with nothing running and nothing unknown, the rest keeps its order."""
    say = _say(_data(running=False, stale_board=False))
    assert PARTS["runs"] not in say, f"something runs in the fixture: {say!r}"
    assert PARTS["unknown"] not in say, f"something is unknown in the fixture: {say!r}"
    parts = ["answer", "counts", "needs"]
    places = _starts(say, parts)
    assert places == sorted(places), (
        f"VOICE-R5 order broken: {dict(zip(parts, places, strict=True))} in {say!r}"
    )
    assert "  " not in say, f"an empty sentence left a double space: {say!r}"
    assert all(sentence.strip(" .") for sentence in split_sentences(say)), f"an empty sentence: {say!r}"
