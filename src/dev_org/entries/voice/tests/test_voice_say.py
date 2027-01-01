"""The spoken sentence, checked on its own (VOICE-R4 to VOICE-R14).

These pin the words a voice tool is read aloud with, built from fields
alone: one unit of time rounded down, an issue spoken with its short
name, worker words quoted cleaned and cut at 160 characters, only the
allowed marks outside quotes, no clock time, at most one question and
last, and every state said with its state word.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import (
    SIMULATED_PREFIX,
    ago_words,
    build_say,
    check_say,
    cut_at_word,
    duration_words,
    issue_phrase,
    quote_text,
    split_sentences,
)


def test_one_unit_of_time_is_rounded_down() -> None:
    """Seconds, then minutes, then hours, then days from 48 hours; just now under one."""
    assert duration_words(0.5) == "just now"
    assert ago_words(0.5) == "just now"
    assert duration_words(1) == "1 second"
    assert duration_words(20) == "20 seconds"
    assert duration_words(59) == "59 seconds"
    assert duration_words(60) == "1 minute"
    assert duration_words(9 * 60 + 58) == "9 minutes"
    assert duration_words(41 * 60) == "41 minutes"
    assert duration_words(3600) == "1 hour"
    assert duration_words(16 * 3600 + 3000) == "16 hours"
    assert duration_words(47 * 3600) == "47 hours"
    assert duration_words(48 * 3600) == "2 days"
    assert ago_words(20) == "20 seconds ago"
    assert ago_words(60) == "1 minute ago"


def test_quoted_text_is_cleaned_and_cut_at_a_word() -> None:
    """Line breaks become spaces, inner quotes single ones, past 160 the rest is cut."""
    assert quote_text("Use the card\nprovider.") == '"Use the card provider."'
    assert quote_text('Say "yes" now.') == "\"Say 'yes' now.\""
    long_text = " ".join(["word"] * 60)
    quoted = quote_text(long_text)
    assert quoted.endswith(" The rest is cut.")
    inside = quoted[1 : quoted.index('"', 1)]
    assert len(inside) <= 160
    assert not inside.endswith(" ")
    no_space = quote_text("x" * 300)
    assert no_space == '"' + "x" * 160 + '" The rest is cut.'


def test_an_issue_is_said_with_its_short_name_or_its_title_cut() -> None:
    """The short name first; with none, the title cut at a word to 32 characters."""
    assert issue_phrase(13, "two-decimal prices") == "issue 13, two-decimal prices"
    assert (
        issue_phrase({"issue": 13, "short_name": None, "title": "Prices show two decimals"})
        == "issue 13, Prices show two decimals"
    )
    assert (
        cut_at_word("The order confirmation e-mail shows the delivery date", 32)
        == "The order confirmation e-mail"
    )
    assert issue_phrase(17, None, title="The order confirmation e-mail shows the delivery date") == (
        "issue 17, The order confirmation e-mail"
    )
    assert issue_phrase(13) == "issue 13"


def test_a_say_is_checked_for_its_marks_its_clock_and_its_question() -> None:
    """Only the allowed marks outside quotes, no clock time, one question and last."""
    assert check_say("Issue 13 is running. It does not need you.") == []
    assert check_say('Issue 13 asked: "What at 09:31 #x?" You can answer by voice.') == []
    assert "a clock time" in check_say("It is 09:31 now.")
    assert any("mark" in problem for problem in check_say("It costs $5 #13."))
    assert "a question that is not last" in check_say("What now? Issue 13 is running.")
    assert "more than one question" in check_say("What now? Really?")
    assert any("first sentence" in problem for problem in check_say("Word " * 30 + ". It is running."))
    assert (
        split_sentences('Asked 41 minutes ago: "Which one? This or that?" You can answer.')[-1]
        == "You can answer."
    )


def _delivery_answer(issue: dict[str, Any]) -> dict[str, Any]:
    """A delivery answer built by hand around one issue object."""
    return {
        "schema": "dev-org.voice.v1",
        "tool": "devorg_delivery",
        "outcome": "ok",
        "reason": None,
        "simulated": True,
        "read_at": "2026-12-02T08:31:00Z",
        "sources": {"log": "ok", "board": "ok", "engine": "ok"},
        "unreachable_since": None,
        "data": {"issue": issue["issue"], "exists": True, "issue_object": issue, "unreachable": []},
    }


def _issue(**changes: Any) -> dict[str, Any]:
    """One issue object with the fields a delivery answer reads."""
    issue: dict[str, Any] = {
        "issue": 13,
        "title": "Prices show two decimals everywhere",
        "short_name": "two-decimal prices",
        "state": "running",
        "since": "2026-12-02T08:21:02Z",
        "attempt": 1,
        "failed_attempts": 0,
        "seen_at": "2026-12-02T08:30:40Z",
        "pr": None,
        "pr_detail": None,
        "waits_for": [],
        "waits_details": [],
        "waiting_reason": None,
        "is_pick": False,
        "needs": None,
        "rows": {
            "latest": {"at": "2026-12-02T08:30:40Z", "spoken": "the engine edited a file"},
            "commits": {"count": 1, "newest_at": "2026-12-02T08:27:55Z"},
            "checks": {"local": None, "pr": None, "run": False},
        },
    }
    issue.update(changes)
    return issue


def test_every_state_is_said_with_its_state_word() -> None:
    """The first sentence of a delivery, for every state (VOICE-E12)."""
    cases = [
        (
            _issue(issue=11, short_name="cart total shipping", state="done", since="2026-12-02T08:20:02Z"),
            "Issue 11, cart total shipping, is done: merged 10 minutes ago.",
        ),
        (
            _issue(
                issue=12,
                short_name="empty cart message",
                state="checking",
                pr=22,
                pr_detail={"state": "open", "opened_at": "2026-12-02T08:20:40Z", "merged_at": None},
            ),
            "Issue 12, empty cart message, is checking: its pull request has waited 10 minutes for checks.",
        ),
        (_issue(), "Issue 13, two-decimal prices, is running: attempt 1, for 9 minutes."),
        (
            _issue(
                issue=14,
                short_name="cart kept when offline",
                state="waiting",
                attempt=None,
                waits_details=[{"issue": 12, "short_name": "empty cart message", "title": None}],
            ),
            "Issue 14, cart kept when offline, is waiting: for issue 12, empty cart message, to merge.",
        ),
        (
            _issue(
                issue=15,
                short_name="card or invoice",
                state="needs you",
                needs={"kind": "question", "asks": "Which one?", "since": "2026-12-02T07:50:00Z"},
                rows={
                    "latest": None,
                    "commits": {"count": 0},
                    "checks": {"local": None, "pr": None, "run": False},
                },
            ),
            "Issue 15, card or invoice, needs you: it asked a question 41 minutes ago.",
        ),
        (
            _issue(
                issue=16,
                short_name="orders export",
                state="partial",
                since="2026-12-01T15:40:24Z",
                needs={"kind": "split", "asks": "a split is proposed", "since": "2026-12-01T15:40:24Z"},
            ),
            "Issue 16, orders export, is partial: it ran out of time 16 hours ago and must be split.",
        ),
        (
            _issue(issue=17, short_name="delivery date email", state="ready", attempt=None, is_pick=True),
            "Issue 17, delivery date email, is ready: it is next to be picked.",
        ),
        (
            _issue(state="quiet"),
            "Issue 13, two-decimal prices, is quiet: no sign of life for 20 seconds.",
        ),
        (
            _issue(
                issue=12,
                short_name="empty cart message",
                state="failed",
                since="2026-12-02T08:30:30Z",
                attempt=1,
                failed_attempts=1,
            ),
            (
                "Issue 12, empty cart message, failed 30 seconds ago: its checks did not pass. "
                "Attempt 2 follows, 1 of 3 failed."
            ),
        ),
    ]
    for issue, expected in cases:
        say = build_say(_delivery_answer(issue))
        assert say.startswith(SIMULATED_PREFIX + expected), say
        assert check_say(say) == [], say


def test_a_long_needs_list_never_loses_its_count() -> None:
    """Six needs: the count stands first, at most three are named, then how many more."""
    entries = [
        {
            "issue": 100 + index,
            "short_name": f"long running work item {index}",
            "title": None,
            "state": "needs you",
            "needs": {
                "kind": "question",
                "asks": "Which?",
                "read_first": None,
                "answer_with": "dev-org answer 1",
            },
        }
        for index in range(6)
    ]
    answer = {
        "schema": "dev-org.voice.v1",
        "tool": "devorg_status",
        "outcome": "ok",
        "reason": None,
        "simulated": True,
        "read_at": "2026-12-02T08:31:00Z",
        "sources": {"log": "ok", "board": "ok", "engine": "ok"},
        "unreachable_since": None,
        "data": {
            "loop": {"state": "running", "since": "2026-12-02T08:00:00Z"},
            "needs_you_count": 6,
            "open_count": 6,
            "running": {"count": 0, "issues": []},
            "checking": {"count": 0, "issues": []},
            "next": {"ready": 0, "waiting": 0, "issues": []},
            "needs_you": {"count": 6, "issues": entries},
            "unreachable": [],
            "sources": {},
        },
    }
    say = build_say(answer)
    assert check_say(say) == [], say
    assert say.startswith(SIMULATED_PREFIX + "The loop is running with no delivery, and 6 things need you.")
    assert "and 3 more" in say
    assert say.count("issue 100,") == 1
    assert "issue 103" not in say


#: The reference records the voice plug-in reads when simulated.
_SHOP = Path(__file__).resolve().parents[5] / "example" / "shop"


def _status_answer(variant: str | None) -> dict[str, Any]:
    """One ``devorg_status`` answer with its ``say``, as the plug-in builds it."""
    answer = LookService(fixture_dir=_SHOP, variant=variant).call("devorg_status", {})
    answer["say"] = build_say(answer)
    return answer


def _log_counts(data: dict[str, Any]) -> list[object]:
    """The counts in a status that only the log knows (VOICE-R13)."""
    counts: list[object] = [data["today"]["failed"], data["today"]["partial"]]
    for group in ("running", "checking", "next"):
        for issue in data[group]["issues"]:
            counts.extend([issue["attempt"], issue["failed_attempts"]])
    return counts


def test_status_with_the_log_down_says_i_do_not_know_instead_of_zero() -> None:
    """Log up: the counts are numbers. Log down: each is null, and the say names the log."""
    up = _status_answer(None)
    assert up["outcome"] == "ok"
    assert up["data"]["today"]["failed"] == 0
    assert up["data"]["running"]["issues"][0]["failed_attempts"] == 0
    assert "I do not know" not in up["say"]
    assert "log" not in up["say"]
    assert check_say(up["say"]) == [], up["say"]

    down = _status_answer("log-down")
    assert down["outcome"] == "unreachable"
    assert down["reason"] == "log"
    assert set(_log_counts(down["data"])) == {None}
    assert down["data"]["count_is_complete"] is False
    assert down["say"].startswith(
        "I cannot read dev-org's log: the connection has been refused for 3 minutes."
    )
    assert "So I do not know what else has happened." in down["say"]
    assert check_say(down["say"]) == [], down["say"]


#: The opening a lost loop puts first in the overview (VOICE-R35).
_LOST_ALARM = "The loop is not running."
#: A title long enough to be cut, for the most crowded lost-loop overview.
_LONG_TITLE = "The order confirmation e-mail shows the delivery date"


def _crowded(issue: dict[str, Any], number: int) -> dict[str, Any]:
    """A copy of ``issue`` with its own number and a long title instead of a short name."""
    return dict(issue, issue=number, short_name=None, title=_LONG_TITLE)


def _crowded_lost_loop(answer: dict[str, Any]) -> dict[str, Any]:
    """The lost-loop answer with five issues that ran and six that need the operator."""
    data = answer["data"]
    ran = data["was_running"][0]
    needs = data["needs_you"]["issues"]
    data["was_running"] = [_crowded(ran, 100 + index) for index in range(5)]
    data["needs_you"]["issues"] = [_crowded(needs[index % 2], 200 + index) for index in range(6)]
    data["needs_you"]["count"] = data["needs_you_count"] = 6
    return answer


def test_the_lost_loop_opening_keeps_the_say_within_its_rules() -> None:
    """With the alarm first, a lost-loop overview still fits VOICE-R4 and VOICE-R10, even crowded."""
    for simulated in (False, True):
        answer = LookService(fixture_dir=_SHOP, variant="loop-killed").call("devorg_status", {})
        answer["simulated"] = simulated
        prefix = SIMULATED_PREFIX if simulated else ""
        plain_say = build_say(answer)
        for say in (plain_say, build_say(_crowded_lost_loop(answer))):
            assert say.startswith(f"{prefix}{_LOST_ALARM} It ended 30 seconds ago"), say
            assert check_say(say) == [], say
