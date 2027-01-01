"""The spoken sentences of steering, pinned for every step and refusal kind.

Each case is one answer a steer tool returns; its ``say`` is built the way
the voice plug-in builds it (``build_say``) and compared with the sentence
said before the read-backs and refusals moved into tables (issue #2251).
"""

from __future__ import annotations

from typing import Any

import pytest

from dev_org.entries.voice.say import build_say
from dev_org.entries.voice.say.steer import REFUSAL_SAYS, STEP_ONE_SAYS

READ_AT = "2026-12-20T12:00:00Z"
ISSUE = {"issue": 12, "short_name": "voice steer", "state": "ready"}
RUN_A = {"issue": 7, "short_name": "night watch"}
RUN_B = {"issue": 8, "short_name": "board sync"}
PICK = {"issue": 9, "short_name": "quiet log"}


def _yes(tool: str, data: dict[str, Any]) -> dict[str, Any]:
    """An answer that asks for a spoken yes first (step one)."""
    return {"tool": tool, "outcome": "needs_yes", "read_at": READ_AT, "data": data}


def _no(reason: str, data: dict[str, Any] | None, tool: str = "devorg_answer") -> dict[str, Any]:
    """An answer that refuses a step for one reason."""
    return {"tool": tool, "outcome": "refused", "reason": reason, "read_at": READ_AT, "data": data}


_ASKED = {**ISSUE, "needs_since": "2026-12-20T11:00:00Z"}
_RUNNING_ISSUE = {**ISSUE, "attempt": 2, "seen_at": "2026-12-20T11:58:00Z"}

STEP_ONE: list[tuple[str, dict[str, Any]]] = [
    (
        "answer-asked",
        _yes(
            "devorg_answer",
            {
                "action": "answer",
                "issue": 12,
                "issue_object": _ASKED,
                "question": "Which branch?",
                "text": "main",
            },
        ),
    ),
    (
        "answer-not-asked",
        _yes("devorg_answer", {"action": "answer", "issue": 12, "issue_object": _ASKED, "text": "main"}),
    ),
    (
        "answer-too-long",
        {
            **_yes(
                "devorg_answer",
                {
                    "action": "answer",
                    "issue": 12,
                    "issue_object": _ASKED,
                    "question": "word " * 120,
                    "text": "more " * 40,
                },
            ),
            "simulated": True,
        },
    ),
    (
        "say-seen",
        _yes(
            "devorg_say",
            {"action": "say", "issue": 12, "issue_object": _RUNNING_ISSUE, "text": "use the cache"},
        ),
    ),
    (
        "say-quiet",
        _yes(
            "devorg_say",
            {"action": "say", "issue": 12, "issue_object": {**ISSUE, "state": "quiet"}, "text": "hello"},
        ),
    ),
    (
        "say-no-sign",
        _yes(
            "devorg_say",
            {"action": "say", "issue": 12, "issue_object": {**ISSUE, "attempt": 1}, "text": "hello"},
        ),
    ),
    ("stop-one", _yes("devorg_loop", {"action": "stop", "running": [RUN_A], "checking_count": 1})),
    ("stop-two", _yes("devorg_loop", {"action": "stop", "running": [RUN_A, RUN_B], "checking_count": 2})),
    ("stop-none", _yes("devorg_loop", {"action": "stop", "running": []})),
    (
        "start-paused",
        _yes(
            "devorg_loop",
            {
                "action": "start",
                "ready_issues": [PICK],
                "pick": PICK,
                "loop": {
                    "state": "paused",
                    "cause_spoken": "The engine failed",
                    "cause_detail": "no credit",
                    "since": "2026-12-20T11:30:00Z",
                },
            },
        ),
    ),
    (
        "start-paused-bare",
        _yes(
            "devorg_loop", {"action": "start", "loop": {"state": "paused", "since": "2026-12-20T11:30:00Z"}}
        ),
    ),
    (
        "start-lost",
        _yes(
            "devorg_loop",
            {
                "action": "start",
                "ready_issues": [PICK, RUN_A],
                "pick": PICK,
                "loop": {"state": "lost", "at": "2026-12-20T10:00:00Z"},
            },
        ),
    ),
    (
        "start-stopped",
        _yes(
            "devorg_loop", {"action": "start", "loop": {"state": "stopped", "since": "2026-12-20T09:00:00Z"}}
        ),
    ),
]

_NUMBER = {"action": "answer", "issue": 99}
_NOT_RUNNING = {"action": "say", "issue": 12}

REFUSALS: list[tuple[str, dict[str, Any]]] = [
    ("code-expired", _no("code_expired", {"action": "answer", "issue": 12})),
    ("code-unknown", _no("code_unknown", {"action": "answer", "issue": 12})),
    ("code-used", _no("code_used", {"action": "start"}, "devorg_loop")),
    ("no-token", _no("no_token", {"action": "start"}, "devorg_loop")),
    ("no-token-no-data", _no("no_token", None)),
    ("not-voice-start", _no("not_voice", {"action": "start"}, "devorg_loop")),
    ("not-voice-stop", _no("not_voice", {"action": "stop"}, "devorg_loop")),
    ("not-voice-say", _no("not_voice", {"action": "say", "issue": 12, "text": "hi"}, "devorg_say")),
    ("not-voice-answer", _no("not_voice", {"action": "answer", "issue": 12, "text": "yes"})),
    (
        "decide-class",
        _no(
            "decide_class",
            {
                "action": "answer",
                "issue": 12,
                "issue_object": {**ISSUE, "needs_answer_with": "dev-org approve 12"},
            },
        ),
    ),
    ("decide-class-bare", _no("decide_class", {"action": "answer", "issue": 12, "issue_object": ISSUE})),
    ("text-empty-answer", _no("text_empty", {"action": "answer", "issue": 12})),
    ("text-empty-say", _no("text_empty", {"action": "say", "issue": 12}, "devorg_say")),
    ("text-too-long", _no("text_too_long", {"action": "say", "issue": 12}, "devorg_say")),
    ("bad-input-loop", _no("bad_input", {"action": "pause"}, "devorg_loop")),
    ("bad-input-candidates", _no("bad_input", {"action": "answer", "candidates": [RUN_A, 8]})),
    ("bad-input-bare", _no("bad_input", {"action": "answer"})),
    ("no-such-answer-waiting", _no("no_such_issue", {**_NUMBER, "question_waiting": RUN_A})),
    ("no-such-answer", _no("no_such_issue", _NUMBER)),
    (
        "no-such-say-running",
        _no("no_such_issue", {"action": "say", "issue": 99, "running": [RUN_A, RUN_B]}, "devorg_say"),
    ),
    ("no-such-say", _no("no_such_issue", {"action": "say", "issue": 99}, "devorg_say")),
    (
        "no-question-waiting",
        _no(
            "no_question", {"action": "answer", "issue": 12, "issue_object": ISSUE, "question_waiting": RUN_A}
        ),
    ),
    ("no-question", _no("no_question", {"action": "answer", "issue": 12, "issue_object": ISSUE})),
    (
        "not-running-question",
        _no(
            "not_running",
            {**_NOT_RUNNING, "issue_object": {**ISSUE, "needs_kind": "question"}, "running": [RUN_A]},
            "devorg_say",
        ),
    ),
    (
        "not-running-split",
        _no("not_running", {**_NOT_RUNNING, "issue_object": {**ISSUE, "needs_kind": "split"}}, "devorg_say"),
    ),
    ("not-running-state", _no("not_running", {**_NOT_RUNNING, "issue_object": ISSUE}, "devorg_say")),
    (
        "changed-answer",
        _no("changed", {"action": "answer", "issue": 12, "issue_object": ISSUE, "state_after": "running"}),
    ),
    ("changed-say", _no("changed", {"action": "say", "issue": 12, "issue_object": ISSUE}, "devorg_say")),
    ("changed-loop", _no("changed", {"action": "start"}, "devorg_loop")),
    ("source-log", _no("log", {"action": "answer", "issue": 12})),
    ("source-board", _no("board", {"action": "answer", "issue": 12})),
    ("source-engine", _no("engine", {"action": "start"}, "devorg_loop")),
]

EXPECTED: dict[str, str] = {
    "answer-asked": (
        'Issue 12, voice steer, has waited 1 hour for your answer. It asked: "Which branch?" '
        'You said: "main" Do you want me to send that answer to issue 12?'
    ),
    "answer-not-asked": (
        'Issue 12, voice steer, has waited 1 hour for your answer. You said: "main" '
        "Do you want me to send that answer to issue 12?"
    ),
    "answer-too-long": (
        'Simulated: Issue 12, voice steer, has waited 1 hour for your answer. You said: "'
        + "more " * 31
        + 'more" The rest is cut. Do you want me to send that answer to issue 12?'
    ),
    "say-seen": (
        'Issue 12, voice steer, is running: attempt 2, last seen 2 minutes ago. You said: "use the cache" '
        "Do you want me to send those words to issue 12?"
    ),
    "say-quiet": (
        'Issue 12, voice steer, is quiet: no sign of life for an unknown time. You said: "hello" '
        "Do you want me to send those words to issue 12?"
    ),
    "say-no-sign": (
        'Issue 12, voice steer, is running: attempt 1, with no sign of life yet. You said: "hello" '
        "Do you want me to send those words to issue 12?"
    ),
    "stop-one": (
        "The loop is running 1 delivery: issue 7, night watch, and 1 pull request waits for checks. "
        "If I stop the loop, issue 7 goes on until its pull request opens, nothing new "
        "starts, and nothing merges. Do you want me to stop the loop?"
    ),
    "stop-two": (
        "The loop is running 2 deliveries: issue 7, night watch and issue 8, board sync, and 2 pull "
        "requests wait for checks. If I stop the loop, issue 7 and issue 8 go on until their pull "
        "requests open, nothing new starts, and nothing merges. Do you want me to stop the loop?"
    ),
    "stop-none": (
        "The loop is running with no delivery. If I stop the loop, nothing new starts, and nothing "
        "merges. Do you want me to stop the loop?"
    ),
    "start-paused": (
        "The loop is paused. The engine failed 30 minutes ago: no credit. 1 issue is ready: issue 9, "
        "quiet log. Do you want me to start the loop?"
    ),
    "start-paused-bare": (
        "The loop is paused. The loop is paused 30 minutes ago. No issue is ready. "
        "Do you want me to start the loop?"
    ),
    "start-lost": (
        "The loop is not running. It ended 2 hours ago without being stopped. Next is issue 9, quiet "
        "log of 2 ready issues. Do you want me to start the loop?"
    ),
    "start-stopped": (
        "The loop is stopped: you stopped it 3 hours ago. No issue is ready. "
        "Do you want me to start the loop?"
    ),
    "code-expired": (
        "That yes came too late: the question ran out after 2 minutes. Nothing was changed. Ask me again."
    ),
    "code-unknown": (
        "I have no open question for that yes. Nothing was done. Tell me again what you want done."
    ),
    "code-used": (
        "That was already done. Nothing was done twice. Ask me for the status to hear where it stands."
    ),
    "no-token": (
        "dev-org does not accept this phone now. Nothing was read. "
        "At a terminal on the hub: dev-org login voice."
    ),
    "no-token-no-data": (
        "dev-org does not accept this phone now. Nothing was read. "
        "At a terminal on the hub: dev-org login voice."
    ),
    "not-voice-start": (
        "The voice bridge cannot take a yes for dev-org yet. Nothing was sent. At a terminal: dev-org start."
    ),
    "not-voice-stop": (
        "The voice bridge cannot take a yes for dev-org yet. Nothing was sent. At a terminal: dev-org stop."
    ),
    "not-voice-say": (
        "The voice bridge cannot take a yes for dev-org yet. Nothing was sent. "
        'At a terminal: dev-org say 12 "hi"'
    ),
    "not-voice-answer": (
        "The voice bridge cannot take a yes for dev-org yet. Nothing was sent. "
        'At a terminal: dev-org answer 12 "yes"'
    ),
    "decide-class": (
        "Issue 12, voice steer, waits for an approval, not an answer. Approving is not done by voice. "
        "Nothing was sent. At a terminal: dev-org approve 12."
    ),
    "decide-class-bare": (
        "Issue 12, voice steer, waits for an approval, not an answer. Approving is not done by voice. "
        "Nothing was sent. At a terminal: dev-org approve."
    ),
    "text-empty-answer": "I got no answer to send. Nothing was sent. Say the answer again.",
    "text-empty-say": "I got no words to send. Nothing was sent. Say the words again.",
    "text-too-long": (
        "That is too long to read back to you. Nothing was sent. Say it in one or two sentences, "
        "or let me pass it to dev-org's lead."
    ),
    "bad-input-loop": "I can only start or stop the loop. Nothing was done. Say start or stop.",
    "bad-input-candidates": (
        "I got no issue number I can use. Nothing was sent. "
        "Which issue do you mean: issue 7, night watch, or 8?"
    ),
    "bad-input-bare": "That is not an issue number I can use. Nothing was sent. Say the issue number again.",
    "no-such-answer-waiting": (
        "There is no issue 99 in this project. Nothing was sent. A question waits on issue 7, night watch."
    ),
    "no-such-answer": "There is no issue 99 in this project. Nothing was sent. No question is waiting.",
    "no-such-say-running": (
        "There is no issue 99 in this project. Nothing was sent. 2 deliveries are running now: "
        "issue 7, night watch and issue 8, board sync."
    ),
    "no-such-say": "There is no issue 99 in this project. Nothing was sent. No delivery is running.",
    "no-question-waiting": (
        "Issue 12, voice steer, has no question waiting. Nothing was sent. "
        "A question waits on issue 7, night watch."
    ),
    "no-question": (
        "Issue 12, voice steer, has no question waiting. Nothing was sent. No question is waiting."
    ),
    "not-running-question": (
        "Nothing is running on issue 12, voice steer, so nobody would hear that. It needs you: it asked "
        "a question. Nothing was sent. Running now: issue 7, night watch."
    ),
    "not-running-split": (
        "Nothing is running on issue 12, voice steer, so nobody would hear that. It needs you: it is "
        "partial and must be split. Nothing was sent. No delivery is running."
    ),
    "not-running-state": (
        "Nothing is running on issue 12, voice steer, so nobody would hear that. It is ready. Nothing "
        "was sent. No delivery is running."
    ),
    "changed-answer": (
        "Issue 12, voice steer, no longer waits for an answer: it is running now. Your answer was not "
        "sent. Tell me again what you want done."
    ),
    "changed-say": (
        "Issue 12, voice steer, is no longer running: it is ready now. Your words were not sent. If they "
        "still matter, let me pass them to dev-org's lead."
    ),
    "changed-loop": "Issue None, has changed. Nothing was done. Tell me again what you want done.",
    "source-log": (
        "I cannot read dev-org's log, so I will not send anything now. Nothing was sent. "
        "Ask me again when the log is back."
    ),
    "source-board": (
        "I cannot read the board, so I will not send anything now. Nothing was sent. "
        "Ask me again when the board is back."
    ),
    "source-engine": (
        "I cannot read the engine, so I will not send anything now. Nothing was sent. "
        "Ask me again when the engine is back."
    ),
}


@pytest.mark.parametrize(
    ("name", "answer"), STEP_ONE + REFUSALS, ids=[case[0] for case in STEP_ONE + REFUSALS]
)
def test_every_steer_sentence_is_said_as_before(name: str, answer: dict[str, Any]) -> None:
    """Every step and refusal kind says the sentence it said before the tables."""
    assert build_say(answer) == EXPECTED[name]


def test_every_table_row_has_a_pinned_case() -> None:
    """A new row in a steer table needs a pinned case here too."""
    covered_reasons = {answer["reason"] for _name, answer in REFUSALS}
    covered_actions = {answer["data"]["action"] for _name, answer in STEP_ONE}
    assert set(REFUSAL_SAYS) <= covered_reasons
    assert set(STEP_ONE_SAYS) <= covered_actions


def test_an_unknown_refusal_kind_gets_one_plain_sentence() -> None:
    """A refusal kind missing from the table falls back to one plain sentence."""
    answer = _no("kind_nobody_wrote", {"action": "answer", "issue": 12})
    assert build_say(answer) == "I do not know. Nothing was read."
