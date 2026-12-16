"""The spoken sentences of steering, refusals and failed answers.

The ``say`` read back when the operator steers the loop or an issue,
when dev-org refuses a step, and when an answer is not a look result.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from dev_org.voice.say.common import (
    MAX_SAY,
    MAX_TOTAL,
    _again_phrase,
    _ago,
    _capitalised,
    _clean_spoken,
    _for,
    _join,
    issue_phrase,
    parse_time,
    quote_text,
)
from dev_org.voice.say.status import _status_kind_phrase


def _steer_phrase(data: dict[str, Any]) -> str:
    """One issue as the steer fields name it, or its number alone."""
    issue = data.get("issue_object")
    if isinstance(issue, dict) and issue.get("issue") is not None:
        return _capitalised(issue_phrase(issue))
    return _capitalised(issue_phrase(data.get("issue")))


def _steer_running_phrases(data: dict[str, Any]) -> list[str]:
    """The running issues a refusal names, each by number and short name."""
    return [issue_phrase(item) for item in (data.get("running") or []) if isinstance(item, dict)]


def _steer_runs_on(data: dict[str, Any]) -> str:
    """What runs on, for a loop that is stopped or stopping (VOICE-E15)."""
    running = [item for item in (data.get("running") or []) if isinstance(item, dict)]
    if not running:
        return ""
    if len(running) == 1:
        return (
            f"{_capitalised(issue_phrase(running[0]))}, runs on after the stop, until its pull request opens."
        )
    names = [_again_phrase(item) for item in running]
    return (
        f"{_join(names, final=' and ').capitalize()}, run on after the stop, until their pull requests open."
    )


def _steer_step1_say(  # noqa: C901, PLR0911, PLR0912, PLR0915 - one read-back per steer action
    answer: dict[str, Any], data: dict[str, Any], now: datetime
) -> str:
    """The read-back before a spoken yes (VOICE-R16, VOICE-E5, E8, E15, E20)."""
    action = data.get("action")
    if action == "answer":
        issue = data.get("issue_object") or {}
        phrase = _steer_phrase(data)
        waited = _for(now, data.get("question_since") or issue.get("needs_since"))
        first = f"{phrase}, has waited {waited} for your answer."
        asked = str(data.get("question") or "")
        said = f"You said: {quote_text(str(data.get('text') or ''))}"
        closing = f"Do you want me to send that answer to issue {data.get('issue')}?"
        full = (
            f"{first} It asked: {quote_text(asked)} {said} {closing}"
            if asked
            else f"{first} {said} {closing}"
        )
        limit = MAX_SAY if answer.get("simulated") else MAX_TOTAL
        if len(full) <= limit:
            return full
        return f"{first} {said} {closing}"
    if action == "say":
        issue = data.get("issue_object") or {}
        phrase = _steer_phrase(data)
        if issue.get("seen_at"):
            state = (
                f"{phrase}, is running: attempt {issue.get('attempt')}, "
                f"last seen {_ago(now, issue.get('seen_at'))}."
            )
        elif issue.get("state") == "quiet":
            state = f"{phrase}, is quiet: no sign of life for {_for(now, issue.get('seen_at'))}."
        else:
            state = f"{phrase}, is running: attempt {issue.get('attempt')}, with no sign of life yet."
        said = f"You said: {quote_text(str(data.get('text') or ''))}"
        return f"{state} {said} Do you want me to send those words to issue {data.get('issue')}?"
    loop = data.get("loop") or {}
    if action == "stop":
        running = data.get("running") or []
        if running:
            names = _join([issue_phrase(item) for item in running if isinstance(item, dict)])
            noun = "delivery" if len(running) == 1 else "deliveries"
            first = f"The loop is running {len(running)} {noun}: {names}"
        else:
            first = "The loop is running with no delivery"
        checking = data.get("checking_count") or 0
        if checking:
            noun = "pull request" if checking == 1 else "pull requests"
            verb = "waits" if checking == 1 else "wait"
            first += f", and {checking} {noun} {verb} for checks"
        first += "."
        if running:
            on = _steer_runs_on(data)
            goes_on = _lower_first(on.removesuffix("runs on after the stop, until its pull request opens."))
            second_body = (
                f"{goes_on}goes on until its pull request opens, nothing new starts, and nothing merges."
            )
            if len(running) > 1:
                names = _join(
                    [_again_phrase(item) for item in running if isinstance(item, dict)], final=" and "
                )
                second_body = (
                    f"{names} go on until their pull requests open, nothing new starts, and nothing merges."
                )
            second = f"If I stop the loop, {second_body}"
        else:
            second = "If I stop the loop, nothing new starts, and nothing merges."
        return f"{first} {second} Do you want me to stop the loop?"
    loop_state = loop.get("state")
    ready = data.get("ready_issues") or []
    pick = data.get("pick")
    if ready and isinstance(pick, dict):
        noun = "issue" if len(ready) == 1 else "issues"
        ready_say = f"{len(ready)} {noun} is ready: {issue_phrase(pick)}." if len(ready) == 1 else ""
        if len(ready) > 1:
            ready_say = f"Next is {issue_phrase(pick)} of {len(ready)} ready issues."
    else:
        ready_say = "No issue is ready."
    if loop_state == "paused":
        cause = _clean_spoken(str(loop.get("cause_spoken") or "The loop is paused"))
        detail = _clean_spoken(str(loop.get("cause_detail") or ""))
        when = _ago(now, loop.get("since"))
        cause_say = f"{cause} {when}: {detail}." if detail else f"{cause} {when}."
        return f"The loop is paused. {cause_say} {ready_say} Do you want me to start the loop?"
    if loop_state == "lost":
        ended = _ago(now, loop.get("at") or loop.get("since"))
        opening = f"The loop is not running. It ended {ended} without being stopped."
        return f"{opening} {ready_say} Do you want me to start the loop?"
    opening = f"The loop is stopped: you stopped it {_ago(now, loop.get('since'))}."
    return f"{opening} {ready_say} Do you want me to start the loop?"


def _steer_step2_say(data: dict[str, Any], now: datetime) -> str:  # noqa: PLR0911 - one say per action
    """What a yes carried out, as dev-org saw it (VOICE-R19, VOICE-E5, E8, E15)."""
    del now
    action = data.get("action")
    seen = bool(data.get("seen"))
    phrase = _steer_phrase(data)
    if action == "answer":
        plain = issue_phrase(data.get("issue_object") or data.get("issue"))
        if not seen:
            return f"Your answer is on its way to {plain}. I have not seen it arrive yet."
        state_after = str(data.get("state_after") or "ready")
        tail = ", and next to be picked" if data.get("is_pick") else ""
        first = (
            f"Your answer is sent to {_lower_first(phrase)}. "
            f"It no longer needs you: it is {state_after}{tail}."
        )
        return f"{first} {_steer_needs_tail(data)}"
    if action == "say":
        plain = issue_phrase(data.get("issue_object") or data.get("issue"))
        if not seen:
            return f"Your words are on their way to {plain}. I have not seen them arrive yet."
        tail = "It does not need you." if not data.get("issue_needs") else "It still needs you."
        return f"Your words reached {plain}: its session has them. {tail}"
    if action == "stop":
        if not seen:
            return "The loop is stopping. I have not seen it stop yet."
        runs_on = _steer_runs_on(data)
        return (
            "The loop is stopped, as you asked: nothing new starts and nothing merges."
            + (f" {runs_on}" if runs_on else "")
        ).strip()
    if not seen:
        return "The loop is starting. I have not seen it start yet."
    pick = data.get("pick")
    if isinstance(pick, dict) and pick.get("issue") is not None:
        return (
            "The loop is running again. It looks at the board every minute, "
            f"and {issue_phrase(pick)}, is next."
        )
    return "The loop is running again. It looks at the board every minute, and no issue is ready."


def _lower_first(text: str) -> str:
    """A capitalised phrase lowered again, mid-sentence."""
    return text[:1].lower() + text[1:] if text else text


def _steer_needs_tail(data: dict[str, Any]) -> str:
    """What still needs the operator after an answer (VOICE-E5)."""
    count = data.get("needs_you_count")
    if not count:
        return "Nothing needs you."
    noun = "thing" if count == 1 else "things"
    verb = "needs" if count == 1 else "need"
    first = data.get("first_need")
    if isinstance(first, dict) and first.get("issue") is not None:
        kind = _status_kind_phrase(first.get("kind"))
        return f"{count} {noun} still {verb} you: {issue_phrase(first)}, {kind}."
    return f"{count} {noun} still {verb} you."


def _steer_terminal(data: dict[str, Any]) -> str:
    """The command to type instead, for a yes the bridge cannot take."""
    action = data.get("action")
    if action == "start":
        return "dev-org start"
    if action == "stop":
        return "dev-org stop"
    quoted = quote_text(str(data.get("text") or ""))
    if action == "say":
        return f"dev-org say {data.get('issue')} {quoted}"
    return f"dev-org answer {data.get('issue')} {quoted}"


def _steer_refusal_say(  # noqa: C901, PLR0911, PLR0912, PLR0915 - one branch per refusal row
    answer: dict[str, Any], data: dict[str, Any], now: datetime
) -> str:
    """Every refusal row, with the one step that would fit (VOICE-R33)."""
    del now
    reason = answer.get("reason")
    tool = str(answer.get("tool") or "")
    action = data.get("action")
    phrase = _steer_phrase(data)
    plain = _lower_first(phrase)
    if reason == "code_expired":
        return (
            "That yes came too late: the question ran out after 2 minutes. Nothing was changed. Ask me again."
        )
    if reason == "code_unknown":
        return "I have no open question for that yes. Nothing was done. Tell me again what you want done."
    if reason == "code_used":
        return "That was already done. Nothing was done twice."
    if reason == "no_token":
        return (
            "dev-org does not accept this phone now. Nothing was read. "
            "At a terminal on the hub: dev-org login voice."
        )
    if reason == "not_voice":
        terminal = _steer_terminal(data)
        ending = terminal if terminal.endswith('"') else f"{terminal}."
        return (
            f"The voice bridge cannot take a yes for dev-org yet. Nothing was sent. At a terminal: {ending}"
        )
    if reason == "decide_class":
        answer_with = _clean_spoken(str((data.get("issue_object") or {}).get("needs_answer_with") or ""))
        terminal = f"At a terminal: {answer_with}." if answer_with else "At a terminal: dev-org approve."
        return (
            f"{phrase}, waits for an approval, not an answer. Approving is not done by voice. "
            f"Nothing was sent. {terminal}"
        )
    if reason == "text_empty":
        if action == "answer":
            return "I got no answer to send. Nothing was sent. Say the answer again."
        return "I got no words to send. Nothing was sent. Say the words again."
    if reason == "text_too_long":
        return (
            "That is too long to read back to you. Nothing was sent. "
            "Say it in one or two sentences, or let me pass it to dev-org's lead."
        )
    if reason == "bad_input":
        if tool == "devorg_loop":
            return "I can only start or stop the loop. Nothing was done."
        candidates = data.get("candidates") or []
        if candidates:
            names = [issue_phrase(item) if isinstance(item, dict) else str(item) for item in candidates]
            asked = _join(names, final=", or ")
            return f"I got no issue number I can use. Nothing was sent. Which issue do you mean: {asked}?"
        return "That is not an issue number I can use. Nothing was sent. Say the issue number again."
    if reason == "no_such_issue":
        number = data.get("issue")
        if action == "answer":
            waiting = data.get("question_waiting")
            if isinstance(waiting, dict):
                return (
                    f"There is no issue {number} in this project. Nothing was sent. "
                    f"A question waits on {issue_phrase(waiting)}."
                )
            return f"There is no issue {number} in this project. Nothing was sent. No question is waiting."
        running = _steer_running_phrases(data)
        if running:
            return (
                f"There is no issue {number} in this project. Nothing was sent. "
                f"Running now: {_join(running)}."
            )
        return f"There is no issue {number} in this project. Nothing was sent. No delivery is running."
    if reason == "no_question":
        waiting = data.get("question_waiting")
        if isinstance(waiting, dict):
            return (
                f"{phrase}, has no question waiting. Nothing was sent. "
                f"A question waits on {issue_phrase(waiting)}."
            )
        return f"{phrase}, has no question waiting. Nothing was sent. No question is waiting."
    if reason == "not_running":
        issue = data.get("issue_object") or {}
        if issue.get("needs_kind") == "question":
            clause = "It needs you: it asked a question."
        elif issue.get("needs_kind") == "split":
            clause = "It needs you: it is partial and must be split."
        else:
            clause = f"It is {issue.get('state')}."
        running = _steer_running_phrases(data)
        tail = f"Running now: {_join(running)}." if running else "No delivery is running."
        return f"Nothing is running on {plain}, so nobody would hear that. {clause} Nothing was sent. {tail}"
    if reason == "changed":
        state_after = str(
            data.get("state_after") or (data.get("issue_object") or {}).get("state") or "changed"
        )
        if action == "answer":
            return (
                f"{phrase}, no longer waits for an answer: it is {state_after} now. "
                "Your answer was not sent. Tell me again what you want done."
            )
        if action == "say":
            return (
                f"{phrase}, is no longer running: it is {state_after} now. "
                "Your words were not sent. If they still matter, let me pass them to dev-org's lead."
            )
        return f"{phrase}, has changed. Nothing was done. Tell me again what you want done."
    if reason == "log" or reason in ("board", "engine"):
        display = {"log": "dev-org's log", "board": "the board", "engine": "the engine"}.get(
            str(reason), str(reason)
        )
        return (
            f"I cannot read {display}, so I will not send anything now. "
            f"Nothing was sent. Ask me again when the {reason} is back."
        )
    return _failure_say(answer)


def _steer_answer_say(answer: dict[str, Any]) -> str:  # noqa: PLR0911 - one say per steer outcome
    """The say of a steer answer, from its fields alone (VOICE-R16 to R36)."""
    now = parse_time(answer.get("read_at")) or datetime.now().astimezone(UTC)
    data = answer.get("data")
    if not isinstance(data, dict):
        if answer.get("reason") == "no_token":
            return _steer_refusal_say(answer, {}, now)
        return _failure_say(answer)
    outcome = answer.get("outcome")
    if outcome == "needs_yes":
        return _steer_step1_say(answer, data, now)
    if outcome in ("ok", "sent") and data.get("event"):
        return _steer_step2_say(data, now)
    if outcome == "nothing" and answer.get("reason") is None and data.get("action") in ("start", "stop"):
        loop = data.get("loop") or {}
        if data.get("action") == "start":
            return "The loop is already running. Nothing was changed."
        if loop.get("state") == "lost":
            return (
                f"The loop is not running. It ended {_ago(now, loop.get('at') or loop.get('since'))} "
                "without being stopped. Nothing was changed."
            )
        runs_on = _steer_runs_on(data)
        return f"The loop is already stopped. {runs_on} Nothing was changed.".replace("  ", " ")
    return _steer_refusal_say(answer, data, now)


def _steer_say(answer: dict[str, Any]) -> str:
    """A steer tool that is declared but not built (the refusal table)."""
    tool = answer.get("tool")
    data = answer.get("data") or {}
    action = data.get("action")
    if tool == "devorg_answer":
        return "Answering a question by voice is not built yet. Nothing was sent."
    if tool == "devorg_say":
        return "Sending words to a running delivery by voice is not built yet. Nothing was sent."
    if action == "stop":
        return "Stopping the loop by voice is not built yet. Nothing was done. At a terminal: dev-org stop."
    return "Starting the loop by voice is not built yet. Nothing was done. At a terminal: dev-org start."


def _bad_input_say(answer: dict[str, Any]) -> str:
    """A call made wrongly, with the step that would fit."""
    tool = answer.get("tool")
    if tool == "devorg_recap":
        return "I can recap today, last night, or yesterday. Nothing was read."
    return "That is not an issue number I can use. Nothing was read."


def _failure_say(answer: dict[str, Any]) -> str:
    """The ``say`` of an answer that is not a look result."""
    reason = answer.get("reason")
    outcome = answer.get("outcome")
    if reason == "timeout":
        return (
            "dev-org did not answer in time, so I do not know its state. "
            "Nothing was changed. Ask me again in a minute."
        )
    if outcome == "not_built" or reason == "not_built":
        return _steer_say(answer)
    if reason == "no_token":
        return (
            "dev-org does not accept this phone now. Nothing was read. "
            "At a terminal on the hub: dev-org login voice."
        )
    if outcome == "bad_input":
        return _bad_input_say(answer)
    return "I do not know. Nothing was read."
