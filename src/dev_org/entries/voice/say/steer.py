"""The spoken sentences of steering, refusals and failed answers.

The ``say`` read back when the operator steers the loop or an issue,
when dev-org refuses a step, and when an answer is not a look result.
Each step and each refusal kind picks its sentence from a table, so a new
kind is one row (issue #2251).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from dev_org.entries.voice.say.common import (
    MAX_FIRST_SAY,
    MAX_SAY,
    MAX_TOTAL,
    SIMULATED_PREFIX,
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
from dev_org.entries.voice.say.status import _status_kind_phrase

StepSay = Callable[[dict[str, Any], dict[str, Any], datetime], str]
"""A read-back before a spoken yes, from the answer, its fields and the time."""

RefusalSay = Callable[[dict[str, Any], dict[str, Any]], str]
"""A refusal's sentence, from the answer and its fields."""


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
    names = _join([issue_phrase(item) for item in running], final=", and ")
    return f"{len(running)} deliveries run on after the stop, until their pull requests open: {names}."


# --------------------------------------------------------------------------
# Step one: the read-back before a spoken yes, one row per steer action
# --------------------------------------------------------------------------


def _step1_answer(answer: dict[str, Any], data: dict[str, Any], now: datetime) -> str:
    """The read-back of an answer to a waiting question (VOICE-E5)."""
    issue = data.get("issue_object") or {}
    waited = _for(now, data.get("question_since") or issue.get("needs_since"))
    first = f"{_steer_phrase(data)}, has waited {waited} for your answer."
    asked = str(data.get("question") or "")
    said = f"You said: {quote_text(str(data.get('text') or ''))}"
    closing = f"Do you want me to send that answer to issue {data.get('issue')}?"
    short = f"{first} {said} {closing}"
    if not asked:
        return short
    full = f"{first} It asked: {quote_text(asked)} {said} {closing}"
    limit = MAX_SAY if answer.get("simulated") else MAX_TOTAL
    return full if len(full) <= limit else short


def _step1_words(answer: dict[str, Any], data: dict[str, Any], now: datetime) -> str:
    """The read-back of words for a running delivery (VOICE-E8)."""
    del answer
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


def _stop_running_clause(running: list[Any], *, named: bool = True) -> str:
    """What the loop runs now, the opening of a stop read-back, named or only counted."""
    if not running:
        return "The loop is running with no delivery"
    noun = "delivery" if len(running) == 1 else "deliveries"
    if not named:
        return f"The loop is running {len(running)} {noun}"
    names = _join([issue_phrase(item) for item in running if isinstance(item, dict)])
    return f"The loop is running {len(running)} {noun}: {names}"


def _stop_first_sentence(
    answer: dict[str, Any], data: dict[str, Any], running: list[Any]
) -> tuple[str, bool]:
    """The first sentence of a stop read-back, and whether it names the deliveries.

    It names them when that fits in its limit with any prefix, and only
    counts them otherwise (VOICE-R4).
    """
    checking = _stop_checking_clause(data)
    first = f"{_stop_running_clause(running)}{checking}."
    prefix = len(SIMULATED_PREFIX) if answer.get("simulated") else 0
    if prefix + len(first) <= MAX_FIRST_SAY:
        return first, True
    return f"{_stop_running_clause(running, named=False)}{checking}.", False


def _stop_checking_clause(data: dict[str, Any]) -> str:
    """The pull requests that wait for checks, if any."""
    checking = data.get("checking_count") or 0
    if not checking:
        return ""
    if checking == 1:
        return ", and 1 pull request waits for checks"
    return f", and {checking} pull requests wait for checks"


def _stop_goes_on(data: dict[str, Any], running: list[Any], *, named: bool = True) -> str:
    """What goes on after a stop, as the second sentence says it.

    When the first sentence only counted the deliveries, this one is
    where each issue is first named, so it keeps its short name (VOICE-R8).
    """
    if len(running) > 1:
        phrase = _again_phrase if named else issue_phrase
        names = _join([phrase(item) for item in running if isinstance(item, dict)], final=" and ")
        return f"{names} go on until their pull requests open, nothing new starts, and nothing merges."
    on = _steer_runs_on(data)
    goes_on = _lower_first(on.removesuffix("runs on after the stop, until its pull request opens."))
    return f"{goes_on}goes on until its pull request opens, nothing new starts, and nothing merges."


def _step1_stop(answer: dict[str, Any], data: dict[str, Any], now: datetime) -> str:
    """The read-back before stopping the loop (VOICE-E15)."""
    del now
    running = data.get("running") or []
    first, named = _stop_first_sentence(answer, data, running)
    if running:
        second = f"If I stop the loop, {_stop_goes_on(data, running, named=named)}"
    else:
        second = "If I stop the loop, nothing new starts, and nothing merges."
    return f"{first} {second} Do you want me to stop the loop?"


def _ready_say(data: dict[str, Any]) -> str:
    """Which issue the loop would pick first, or that none is ready."""
    ready = data.get("ready_issues") or []
    pick = data.get("pick")
    if not ready or not isinstance(pick, dict):
        return "No issue is ready."
    if len(ready) == 1:
        return f"1 issue is ready: {issue_phrase(pick)}."
    return f"Next is {issue_phrase(pick)} of {len(ready)} ready issues."


def _paused_opening(loop: dict[str, Any], now: datetime) -> str:
    """Why a paused loop is paused, and since when."""
    cause = _clean_spoken(str(loop.get("cause_spoken") or "The loop is paused"))
    detail = _clean_spoken(str(loop.get("cause_detail") or ""))
    when = _ago(now, loop.get("since"))
    cause_say = f"{cause} {when}: {detail}." if detail else f"{cause} {when}."
    return f"The loop is paused. {cause_say}"


def _lost_opening(loop: dict[str, Any], now: datetime) -> str:
    """A loop that ended without being stopped."""
    ended = _ago(now, loop.get("at") or loop.get("since"))
    return f"The loop is not running. It ended {ended} without being stopped."


def _stopped_opening(loop: dict[str, Any], now: datetime) -> str:
    """A loop the operator stopped."""
    return f"The loop is stopped: you stopped it {_ago(now, loop.get('since'))}."


_LOOP_OPENINGS: dict[str, Callable[[dict[str, Any], datetime], str]] = {
    "paused": _paused_opening,
    "lost": _lost_opening,
}
"""The opening of a start read-back, by loop state; any other state is stopped."""


def _step1_start(answer: dict[str, Any], data: dict[str, Any], now: datetime) -> str:
    """The read-back before starting the loop (VOICE-E20)."""
    del answer
    loop = data.get("loop") or {}
    opening = _LOOP_OPENINGS.get(str(loop.get("state")), _stopped_opening)(loop, now)
    return f"{opening} {_ready_say(data)} Do you want me to start the loop?"


STEP_ONE_SAYS: dict[str, StepSay] = {
    "answer": _step1_answer,
    "say": _step1_words,
    "stop": _step1_stop,
}
"""The read-back by steer action; any other action is a start."""


def _steer_step1_say(answer: dict[str, Any], data: dict[str, Any], now: datetime) -> str:
    """The read-back before a spoken yes (VOICE-R16, VOICE-E5, E8, E15, E20)."""
    return STEP_ONE_SAYS.get(str(data.get("action")), _step1_start)(answer, data, now)


# --------------------------------------------------------------------------
# Step two: what a yes carried out, one row per steer action
# --------------------------------------------------------------------------


def _step2_answer(data: dict[str, Any]) -> str:
    """An answer sent, and what still needs the operator (VOICE-E5)."""
    plain = issue_phrase(data.get("issue_object") or data.get("issue"))
    if not data.get("seen"):
        return f"Your answer is on its way to {plain}. I have not seen it arrive yet."
    state_after = str(data.get("state_after") or "ready")
    tail = ", and next to be picked" if data.get("is_pick") else ""
    first = (
        f"Your answer is sent to {_lower_first(_steer_phrase(data))}. "
        f"It no longer needs you: it is {state_after}{tail}."
    )
    return f"{first} {_steer_needs_tail(data)}"


def _step2_words(data: dict[str, Any]) -> str:
    """Words sent to a running delivery (VOICE-E8)."""
    plain = issue_phrase(data.get("issue_object") or data.get("issue"))
    if not data.get("seen"):
        return f"Your words are on their way to {plain}. I have not seen them arrive yet."
    tail = "It does not need you." if not data.get("issue_needs") else "It still needs you."
    return f"Your words reached {plain}: its session has them. {tail}"


def _step2_stop(data: dict[str, Any]) -> str:
    """A loop stopped, and what runs on (VOICE-E15)."""
    if not data.get("seen"):
        return "The loop is stopping. I have not seen it stop yet."
    runs_on = _steer_runs_on(data)
    return (
        "The loop is stopped, as you asked: nothing new starts and nothing merges."
        + (f" {runs_on}" if runs_on else "")
    ).strip()


def _step2_start(data: dict[str, Any]) -> str:
    """A loop started, and which issue is next."""
    if not data.get("seen"):
        return "The loop is starting. I have not seen it start yet."
    pick = data.get("pick")
    if isinstance(pick, dict) and pick.get("issue") is not None:
        return (
            "The loop is running again. It looks at the board every minute, "
            f"and {issue_phrase(pick)}, is next."
        )
    return "The loop is running again. It looks at the board every minute, and no issue is ready."


STEP_TWO_SAYS: dict[str, Callable[[dict[str, Any]], str]] = {
    "answer": _step2_answer,
    "say": _step2_words,
    "stop": _step2_stop,
}
"""What a yes carried out, by steer action; any other action is a start."""


def _steer_step2_say(data: dict[str, Any], now: datetime) -> str:
    """What a yes carried out, as dev-org saw it (VOICE-R19, VOICE-E5, E8, E15)."""
    del now
    return STEP_TWO_SAYS.get(str(data.get("action")), _step2_start)(data)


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


# --------------------------------------------------------------------------
# Refusals: one row per refusal kind (VOICE-R33)
# --------------------------------------------------------------------------

_PHONE_REFUSED_SAY = (
    "dev-org does not accept this phone now. Nothing was read. At a terminal on the hub: dev-org login voice."
)


def _said(text: str) -> RefusalSay:
    """A refusal row that always says the same sentence."""

    def say(answer: dict[str, Any], data: dict[str, Any]) -> str:
        del answer, data
        return text

    return say


def _refuse_not_voice(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """The bridge cannot take a yes: the command to type instead."""
    del answer
    terminal = _steer_terminal(data)
    ending = terminal if terminal.endswith('"') else f"{terminal}."
    return f"The voice bridge cannot take a yes for dev-org yet. Nothing was sent. At a terminal: {ending}"


def _refuse_decide_class(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """An approval asked for by voice, which voice does not do."""
    del answer
    answer_with = _clean_spoken(str((data.get("issue_object") or {}).get("needs_answer_with") or ""))
    terminal = f"At a terminal: {answer_with}." if answer_with else "At a terminal: dev-org approve."
    return (
        f"{_steer_phrase(data)}, waits for an approval, not an answer. Approving is not done by voice. "
        f"Nothing was sent. {terminal}"
    )


def _refuse_text_empty(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """Nothing heard to send."""
    del answer
    if data.get("action") == "answer":
        return "I got no answer to send. Nothing was sent. Say the answer again."
    return "I got no words to send. Nothing was sent. Say the words again."


def _refuse_bad_input(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """A call made wrongly, with the issues it may have meant."""
    if str(answer.get("tool") or "") == "devorg_loop":
        return "I can only start or stop the loop. Nothing was done. Say start or stop."
    candidates = data.get("candidates") or []
    if not candidates:
        return "That is not an issue number I can use. Nothing was sent. Say the issue number again."
    names = [issue_phrase(item) if isinstance(item, dict) else str(item) for item in candidates]
    asked = _join(names, final=", or ")
    return f"I got no issue number I can use. Nothing was sent. Which issue do you mean: {asked}?"


def _waiting_tail(data: dict[str, Any]) -> str:
    """Where a question waits, or that none does."""
    waiting = data.get("question_waiting")
    if isinstance(waiting, dict):
        return f"A question waits on {issue_phrase(waiting)}."
    return "No question is waiting."


def _running_tail(data: dict[str, Any]) -> str:
    """What runs now, or that nothing does."""
    running = _steer_running_phrases(data)
    if len(running) > 1:
        return f"{len(running)} deliveries are running now: {_join(running)}."
    return f"Running now: {_join(running)}." if running else "No delivery is running."


def _refuse_no_such_issue(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """An issue number that is not in the project."""
    del answer
    tail = _waiting_tail(data) if data.get("action") == "answer" else _running_tail(data)
    return f"There is no issue {data.get('issue')} in this project. Nothing was sent. {tail}"


def _refuse_no_question(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """An answer for an issue that asked nothing."""
    del answer
    return f"{_steer_phrase(data)}, has no question waiting. Nothing was sent. {_waiting_tail(data)}"


_NEEDS_CLAUSES = {
    "question": "It needs you: it asked a question.",
    "split": "It needs you: it is partial and must be split.",
}
"""Why an issue that is not running needs the operator, by need kind."""


def _refuse_not_running(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """Words for an issue nothing is running on."""
    del answer
    issue = data.get("issue_object") or {}
    clause = _NEEDS_CLAUSES.get(str(issue.get("needs_kind")), f"It is {issue.get('state')}.")
    plain = _lower_first(_steer_phrase(data))
    return (
        f"Nothing is running on {plain}, so nobody would hear that. {clause} Nothing was sent. "
        f"{_running_tail(data)}"
    )


_CHANGED_SAYS = {
    "answer": (
        "{phrase}, no longer waits for an answer: it is {state} now. "
        "Your answer was not sent. Tell me again what you want done."
    ),
    "say": (
        "{phrase}, is no longer running: it is {state} now. "
        "Your words were not sent. If they still matter, let me pass them to dev-org's lead."
    ),
}
"""An issue that changed before the yes, by steer action."""


def _refuse_changed(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """An issue that changed between the read-back and the yes."""
    del answer
    state_after = str(data.get("state_after") or (data.get("issue_object") or {}).get("state") or "changed")
    default = "{phrase}, has changed. Nothing was done. Tell me again what you want done."
    template = _CHANGED_SAYS.get(str(data.get("action")), default)
    return template.format(phrase=_steer_phrase(data), state=state_after)


_SOURCE_NAMES = {"log": "dev-org's log", "board": "the board", "engine": "the engine"}
"""A source dev-org could not read, as it is said."""


def _refuse_source(answer: dict[str, Any], data: dict[str, Any]) -> str:
    """A source that could not be read, so nothing is sent."""
    del data
    reason = str(answer.get("reason"))
    return (
        f"I cannot read {_SOURCE_NAMES.get(reason, reason)}, so I will not send anything now. "
        f"Nothing was sent. Ask me again when the {reason} is back."
    )


REFUSAL_SAYS: dict[str, RefusalSay] = {
    "code_expired": _said(
        "That yes came too late: the question ran out after 2 minutes. Nothing was changed. Ask me again."
    ),
    "code_unknown": _said(
        "I have no open question for that yes. Nothing was done. Tell me again what you want done."
    ),
    "code_used": _said(
        "That was already done. Nothing was done twice. Ask me for the status to hear where it stands."
    ),
    "no_token": _said(_PHONE_REFUSED_SAY),
    "not_voice": _refuse_not_voice,
    "decide_class": _refuse_decide_class,
    "text_empty": _refuse_text_empty,
    "text_too_long": _said(
        "That is too long to read back to you. Nothing was sent. "
        "Say it in one or two sentences, or let me pass it to dev-org's lead."
    ),
    "bad_input": _refuse_bad_input,
    "no_such_issue": _refuse_no_such_issue,
    "no_question": _refuse_no_question,
    "not_running": _refuse_not_running,
    "changed": _refuse_changed,
    "log": _refuse_source,
    "board": _refuse_source,
    "engine": _refuse_source,
}
"""The sentence of each refusal kind; a kind missing here gets the plain failure sentence."""


def _steer_refusal_say(answer: dict[str, Any], data: dict[str, Any], now: datetime) -> str:
    """Every refusal row, with the one step that would fit (VOICE-R33)."""
    del now
    row = REFUSAL_SAYS.get(str(answer.get("reason")))
    if row is None:
        return _failure_say(answer)
    return row(answer, data)


# --------------------------------------------------------------------------
# The whole steer answer
# --------------------------------------------------------------------------


def _is_already(answer: dict[str, Any], data: dict[str, Any]) -> bool:
    """Whether a loop step found the loop already where it was asked to be."""
    return (
        answer.get("outcome") == "nothing"
        and answer.get("reason") is None
        and data.get("action") in ("start", "stop")
    )


def _already_say(data: dict[str, Any], now: datetime) -> str:
    """A loop already running, already stopped, or ended on its own."""
    if data.get("action") == "start":
        return "The loop is already running. Nothing was changed."
    loop = data.get("loop") or {}
    if loop.get("state") == "lost":
        return (
            f"The loop is not running. It ended {_ago(now, loop.get('at') or loop.get('since'))} "
            "without being stopped. Nothing was changed."
        )
    runs_on = _steer_runs_on(data)
    return f"The loop is already stopped. {runs_on} Nothing was changed.".replace("  ", " ")


def _steer_answer_say(answer: dict[str, Any]) -> str:
    """The say of a steer answer, from its fields alone (VOICE-R16 to R36)."""
    now = parse_time(answer.get("read_at")) or datetime.now().astimezone(UTC)
    data = answer.get("data")
    if not isinstance(data, dict):
        return _PHONE_REFUSED_SAY if answer.get("reason") == "no_token" else _failure_say(answer)
    outcome = answer.get("outcome")
    if outcome == "needs_yes":
        return _steer_step1_say(answer, data, now)
    if outcome in ("ok", "sent") and data.get("event"):
        return _steer_step2_say(data, now)
    if _is_already(answer, data):
        return _already_say(data, now)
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
        return "That is not a time I can recap. Nothing was read. Ask me for today, last night, or yesterday."
    return "That is not an issue number I can use. Nothing was read. Say the issue number again."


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
        return _PHONE_REFUSED_SAY
    if outcome == "bad_input":
        return _bad_input_say(answer)
    return "I do not know. Nothing was read."
