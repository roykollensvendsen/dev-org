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
from typing import TYPE_CHECKING, Any

from dev_org.entries.voice.say.common import (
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
    first_or_split,
    issue_phrase,
    issues_named_in,
    named_once,
    needs_words,
    outside_quotes,
    parse_time,
    quote_text,
    split_sentences,
)
from dev_org.entries.voice.say.delivery import _delivery_say, _next_say, _recap_say
from dev_org.entries.voice.say.status import _needs_me_say, _status_say, _whats_new_say
from dev_org.entries.voice.say.steer import _failure_say, _steer_answer_say

if TYPE_CHECKING:
    from collections.abc import Callable


#: The tools that steer the loop; their answers are spoken by the steer builder.
_STEER_TOOLS = frozenset(("devorg_answer", "devorg_say", "devorg_loop"))
#: An outcome that means the tool built nothing to read from.
_FAILED_OUTCOMES = frozenset(("not_built", "bad_input"))
#: The phrasing of each kind of look question, keyed by the tool that asks it.
_BUILDERS: dict[str, Callable[[dict[str, Any], dict[str, Any], _Opts], str]] = {
    "devorg_status": _status_say,
    "devorg_whats_new": _whats_new_say,
    "devorg_needs_me": _needs_me_say,
    "devorg_delivery": _delivery_say,
    "devorg_next": _next_say,
    "devorg_recap": _recap_say,
}
#: What to leave out, in order, while a look answer is too long to speak.
_ATTEMPTS = (
    _Opts(),
    _Opts(drop_counts=True),
    _Opts(drop_counts=True, drop_quotes=True),
    _Opts(drop_counts=True, drop_quotes=True, max_needs=2),
    _Opts(drop_counts=True, drop_quotes=True, max_needs=1),
)


def build_say(answer: dict[str, Any]) -> str:
    """The ``say`` of one whole answer, built again from its fields (VOICE-R3).

    The answer is the object a voice tool returns, without its ``say``
    (or with it; it is rebuilt either way). Simulate mode puts its
    prefix in front, and the result fits its limits with that prefix.
    Each issue keeps its short name at its first naming only (VOICE-R8).
    """
    return named_once(_built_say(answer), issues_named_in(answer.get("data")))


def _built_say(answer: dict[str, Any]) -> str:
    """The ``say`` of one answer, before repeated short names are cut."""
    prefix = SIMULATED_PREFIX if answer.get("simulated") else ""
    fixed = _fixed_say(answer)
    if fixed is not None:
        return f"{prefix}{fixed}"
    ctx: dict[str, Any] = {
        "now": parse_time(answer.get("read_at")) or datetime.now().astimezone(),
        "sources": answer.get("sources") or {},
    }
    builder = _BUILDERS[str(answer.get("tool"))]
    return _fitted_say(builder, answer["data"], ctx, prefix)


def _fixed_say(answer: dict[str, Any]) -> str | None:
    """The ``say`` of a steer or failed answer, or None for a look answer."""
    if answer.get("reason") == "timeout":
        return _failure_say(answer)
    if str(answer.get("tool")) in _STEER_TOOLS or answer.get("reason") == "no_token":
        return _steer_answer_say(answer)
    if (
        not isinstance(answer.get("data"), dict)
        or str(answer.get("tool")) not in _BUILDERS
        or answer.get("outcome") in _FAILED_OUTCOMES
    ):
        return _failure_say(answer)
    return None


def _fitted_say(
    builder: Callable[[dict[str, Any], dict[str, Any], _Opts], str],
    data: dict[str, Any],
    ctx: dict[str, Any],
    prefix: str,
) -> str:
    """The first attempt that fits its limits, or else the shortest one."""
    best = ""
    for opts in _ATTEMPTS:
        candidate = f"{prefix}{builder(data, ctx, opts)}"
        if _fits(candidate):
            return candidate
        if not best or len(candidate) < len(best):
            best = candidate
    return best


def _fits(say: str) -> bool:
    """Whether a ``say`` is short enough, and passes its check or its first sentence fits."""
    return len(say) <= MAX_TOTAL and (not check_say(say) or _first_fits(say))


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
    "first_or_split",
    "issue_phrase",
    "needs_words",
    "outside_quotes",
    "parse_time",
    "quote_text",
    "split_sentences",
]
