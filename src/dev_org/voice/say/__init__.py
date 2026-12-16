"""Build the sentence a voice tool is read aloud from, and nothing else.

Every ``say`` is built in this package from the fields of its own answer: the same
record in gives the same words out, and no other text is read aloud. The
rules are VOICE-R3 to VOICE-R15: one line, at most 400 characters with
any ``Simulated: `` prefix, a first sentence that stands alone, a fixed
order with what needs the operator counted first and named last, one
unit of time rounded down, an issue spoken with its short name, a pull
request spoken as "its pull request", and only the marks the ear can
take outside double quotes.

This package knows no records and no clock of its own. It reads the
answer it is handed, so every sentence can be rebuilt from its fields.
Here the answer is routed to its builder; the words live beside it:
:mod:`.common` (limits, times, names and the check), :mod:`.status`
(status, news and what needs the operator), :mod:`.delivery` (one
delivery, what comes next and a recap) and :mod:`.steer` (steering,
refusals and failed answers).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from dev_org.voice.say.common import (
    MAX_FIRST_SAY,
    MAX_QUOTED,
    MAX_SAY,
    MAX_SHORT_NAME,
    MAX_TOTAL,
    SIMULATED_PREFIX,
    _Opts,
    ago_words,
    check_say,
    cut_at_word,
    duration_words,
    issue_phrase,
    needs_words,
    outside_quotes,
    parse_time,
    quote_text,
    split_sentences,
)
from dev_org.voice.say.delivery import _delivery_say, _next_say, _recap_say
from dev_org.voice.say.status import _needs_me_say, _status_say, _whats_new_say
from dev_org.voice.say.steer import _failure_say, _steer_answer_say


def build_say(answer: dict[str, Any]) -> str:
    """The ``say`` of one whole answer, built again from its fields (VOICE-R3).

    The answer is the object a voice tool returns, without its ``say``
    (or with it; it is rebuilt either way). Simulate mode puts its
    prefix in front, and the result fits its limits with that prefix.
    """
    simulated = bool(answer.get("simulated"))
    ctx: dict[str, Any] = {
        "now": parse_time(answer.get("read_at")) or datetime.now().astimezone(),
        "sources": answer.get("sources") or {},
    }
    data = answer.get("data")
    if answer.get("reason") == "timeout":
        say = _failure_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    if (
        str(answer.get("tool")) in ("devorg_answer", "devorg_say", "devorg_loop")
        or answer.get("reason") == "no_token"
    ):
        say = _steer_answer_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    if not isinstance(data, dict):
        say = _failure_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    builders = {
        "devorg_status": _status_say,
        "devorg_whats_new": _whats_new_say,
        "devorg_needs_me": _needs_me_say,
        "devorg_delivery": _delivery_say,
        "devorg_next": _next_say,
        "devorg_recap": _recap_say,
    }
    builder = builders.get(str(answer.get("tool")))
    if builder is None or answer.get("outcome") in ("not_built", "bad_input"):
        say = _failure_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    attempts = [
        _Opts(),
        _Opts(drop_counts=True),
        _Opts(drop_counts=True, drop_quotes=True),
        _Opts(drop_counts=True, drop_quotes=True, max_needs=2),
        _Opts(drop_counts=True, drop_quotes=True, max_needs=1),
    ]
    best = ""
    for opts in attempts:
        say = builder(data, ctx, opts)
        candidate = f"{SIMULATED_PREFIX}{say}" if simulated else say
        if len(candidate) <= MAX_TOTAL and (not check_say(candidate) or _first_fits(candidate)):
            return candidate
        if not best or len(candidate) < len(best):
            best = candidate
    return best


def _first_fits(say: str) -> bool:
    """Whether the first sentence alone fits, whatever else is wrong."""
    sentences = split_sentences(say)
    return bool(sentences) and len(sentences[0]) <= MAX_FIRST_SAY


__all__ = [
    "MAX_FIRST_SAY",
    "MAX_QUOTED",
    "MAX_SAY",
    "MAX_SHORT_NAME",
    "MAX_TOTAL",
    "SIMULATED_PREFIX",
    "ago_words",
    "build_say",
    "check_say",
    "cut_at_word",
    "duration_words",
    "issue_phrase",
    "needs_words",
    "outside_quotes",
    "parse_time",
    "quote_text",
    "split_sentences",
]
