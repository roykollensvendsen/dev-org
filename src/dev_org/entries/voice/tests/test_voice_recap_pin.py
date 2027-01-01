"""The spoken recap, pinned word for word (issue #2434).

The recap's look answer was rebuilt from small steps; these answers were
taken before that change and must stay the same after it. The reference
shop holds a running delivery, an ended (done) one and two that wait for
the operator, so one recap covers all three kinds of session.
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import build_say

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"

NEEDS = "Needs you: issue 16, orders export, a split; issue 15, card or invoice, a question."

TODAY_4 = "Today dev-org has worked on 4 issues, and 2 things need you now."
DONE_11 = "Done: issue 11, cart total shipping."

PINNED: list[tuple[str | None, str, list[str]]] = [
    (
        None,
        "today",
        [
            TODAY_4,
            "Of the 4: 1 is done, 1 is checking, 1 is running and 1 asked a question.",
            DONE_11,
            "Nothing failed.",
            NEEDS,
        ],
    ),
    (
        None,
        "night",
        [
            "Last night dev-org did nothing, and 2 things need you now.",
            "The loop was not running, and the log holds nothing from those hours.",
            NEEDS,
        ],
    ),
    (
        None,
        "yesterday",
        [
            "Yesterday dev-org worked on 1 issue, and 2 things need you now.",
            "Of the 1: 1 is partial.",
            "Nothing failed.",
            NEEDS,
        ],
    ),
    (
        "checks-red",
        "today",
        [
            TODAY_4,
            "Of the 4: 1 is done, 2 are running and 1 asked a question.",
            DONE_11,
            "Failed: issue 12, empty cart message.",
            NEEDS,
        ],
    ),
    (
        "quiet",
        "today",
        [
            "Today dev-org has worked on 5 issues, and 2 things need you now.",
            "Of the 5: 1 is done, 1 is checking, 1 is quiet, 1 asked a question and 1 is running.",
            DONE_11,
            "Nothing failed.",
            NEEDS,
        ],
    ),
    (
        "empty",
        "today",
        [
            "Today dev-org has worked on no issue, and nothing needs you.",
            "The loop is running, and no issue is ready.",
        ],
    ),
]


def _recap(variant: str | None, period: str) -> dict[str, Any]:
    """One recap answer from the reference shop."""
    return LookService(fixture_dir=FIXTURE, variant=variant).call("devorg_recap", {"period": period})


@pytest.mark.parametrize(("variant", "period", "said"), PINNED)
def test_the_recap_says_the_same_words(variant: str | None, period: str, said: list[str]) -> None:
    """Running, ended and waiting sessions are spoken as before."""
    assert build_say(_recap(variant, period)) == " ".join(said)


def test_the_recap_fields_for_running_ended_and_waiting_sessions() -> None:
    """The fields under today's recap: who ran, who ended, who waits."""
    data = _recap(None, "today")["data"]
    assert data["worked_on"] == [11, 12, 13, 15]
    assert data["failed"] == []
    assert data["by_state"] == {"done": 1, "checking": 1, "running": 1, "needs you": 1}
    assert [(d["issue"], d["state"]) for d in data["worked_on_details"]] == [
        (11, "done"),
        (12, "checking"),
        (13, "running"),
        (15, "needs you"),
    ]
    assert [(d["issue"], d["short_name"]) for d in data["done_details"]] == [(11, "cart total shipping")]
    assert [item["issue"] for item in data["needs_items"]] == [16, 15]
    assert data["loop_ran"] is True
    assert data["needs_you_count"] == 2


def test_a_bad_period_keeps_its_empty_fields() -> None:
    """A period the recap does not know is refused with empty fields."""
    answer = _recap(None, "week")
    assert answer["outcome"] == "bad_input"
    assert answer["data"] == {
        "period": "week",
        "worked_on": None,
        "worked_on_details": [],
        "by_state": {},
        "failed": [],
        "done_details": [],
        "loop_ran": None,
        "needs_you_count": None,
        "needs_items": [],
        "unreachable": [],
    }
