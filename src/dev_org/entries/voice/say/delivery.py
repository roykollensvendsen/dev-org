"""The spoken sentences of one delivery, of what comes next, and of a recap.

The ``say`` of ``devorg_delivery``, ``devorg_next`` and ``devorg_recap``,
built from the fields of the answer alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.voice.say.common import (
    _ago,
    _capitalised,
    _clean_spoken,
    _for,
    _is_are,
    _join,
    _loop_state_words,
    _Opts,
    first_or_split,
    issue_phrase,
    needs_words,
    quote_text,
)
from dev_org.entries.voice.say.status import (
    _lost_details,
    _lost_opening,
    _no_such_issue_say,
    _pr_detail,
    _pr_opened,
    _terminal_sentence,
)

if TYPE_CHECKING:
    from datetime import datetime


def _done_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A done delivery at the head of its answer."""
    merged = _pr_detail(issue).get("merged_at") or issue.get("since")
    return [f"{phrase}, is done: merged {_ago(now, merged)}."]


def _checking_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A checking delivery at the head of its answer."""
    waited = _for(now, _pr_opened(issue))
    return [f"{phrase}, is checking: its pull request has waited {waited} for checks."]


def _running_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A running delivery at the head of its answer."""
    return [f"{phrase}, is running: attempt {issue.get('attempt')}, for {_for(now, issue.get('since'))}."]


def _quiet_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A quiet delivery at the head of its answer."""
    return [f"{phrase}, is quiet: no sign of life for {_for(now, issue.get('seen_at'))}."]


def _waiting_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A waiting delivery at the head of its answer."""
    del now
    whole = f"{phrase}, is waiting: {_waiting_tail(issue)}."
    waits = issue.get("waits_details") or []
    if not waits:
        return [whole]
    later = f"It waits for {issue_phrase(waits[0])}."
    return first_or_split(whole, f"{phrase}, is waiting for another issue to merge.", later)


def _needs_you_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A needs-you delivery at the head of its answer."""
    needs = issue.get("needs") or {}
    when = needs.get("since") or issue.get("since")
    return [f"{phrase}, needs you: it asked a question {_ago(now, when)}."]


def _partial_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A partial delivery at the head of its answer."""
    return [f"{phrase}, is partial: it ran out of time {_ago(now, issue.get('since'))} and must be split."]


def _ready_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A ready delivery at the head of its answer."""
    del now
    tail = "it is next to be picked" if issue.get("is_pick") else "it waits for its turn"
    return [f"{phrase}, is ready: {tail}."]


def _failed_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A failed delivery at the head of its answer."""
    follows = (issue.get("attempt") or 1) + 1
    return [
        f"{phrase}, failed {_ago(now, issue.get('since'))}: its checks did not pass.",
        f"Attempt {follows} follows, {issue.get('failed_attempts')} of 3 failed.",
    ]


def _delivery_first_sentences(issue: dict[str, Any], now: datetime) -> list[str]:
    """The first sentence of a delivery answer, for every state (VOICE-E12)."""
    phrase = _capitalised(issue_phrase(issue))
    builders = {
        "done": _done_first,
        "checking": _checking_first,
        "running": _running_first,
        "quiet": _quiet_first,
        "waiting": _waiting_first,
        "needs you": _needs_you_first,
        "partial": _partial_first,
        "ready": _ready_first,
        "failed": _failed_first,
    }
    builder = builders.get(str(issue.get("state")))
    if builder is None:
        return [f"{phrase}, is {issue.get('state')}."]
    return builder(issue, now, phrase)


def _waiting_tail(issue: dict[str, Any]) -> str:
    """What a waiting delivery waits for, after ``is waiting``."""
    waits = issue.get("waits_details") or []
    if waits:
        return f"for {issue_phrase(waits[0])}, to merge"
    if issue.get("waiting_reason") == "loop":
        return "for the loop"
    if issue.get("waiting_reason") == "to_be_marked_ready":
        return "to be marked ready"
    return "for its turn"


def _commit_clause(commits: dict[str, Any], now: datetime) -> str:
    """The commits on a branch, as one checked clause."""
    count = commits.get("count")
    if count:
        noun = "commit" if count == 1 else "commits"
        verb = "is" if count == 1 else "are"
        return f"{count} {noun} {verb} on its branch, from {_ago(now, commits.get('newest_at'))}"
    return "no commit is on its branch yet" if count == 0 and commits else ""


def _checks_clause(issue: dict[str, Any], checks: dict[str, Any]) -> str:
    """The checks that have run, as one checked clause."""
    if checks.get("pr") == "waiting":
        return "its pull request waits for checks"
    if checks.get("pr") == "passed":
        return "its pull request passed its checks"
    if not checks.get("run") and issue.get("pr") is None and not _pr_detail(issue):
        return "no checks have run"
    if checks.get("local") == "passed":
        return "its local checks passed"
    if checks.get("local") == "failed":
        return "its local checks failed"
    return ""


def _pr_clause(issue: dict[str, Any], now: datetime, rows: dict[str, Any], *, skip_pr: bool) -> str:
    """The pull request itself, as one checked clause."""
    if skip_pr:
        return ""
    pr = _pr_detail(issue)
    if not pr:
        return "there is no pull request yet" if rows.get("checks") is not None else ""
    if pr.get("state") == "open":
        return "its pull request is open"
    if pr.get("state") == "draft":
        return "its pull request is a draft"
    if pr.get("state") == "merged":
        return f"its pull request merged {_ago(now, pr.get('merged_at'))}"
    return ""


def _checked_sentence(issue: dict[str, Any], now: datetime, *, skip_pr: bool = False) -> str:
    """What dev-org checked on a branch, separate from what was seen (VOICE-R11)."""
    rows = issue.get("rows") or {}
    clauses = [
        clause
        for clause in (
            _commit_clause(rows.get("commits") or {}, now),
            _checks_clause(issue, rows.get("checks") or {}),
            _pr_clause(issue, now, rows, skip_pr=skip_pr),
        )
        if clause
    ]
    if not clauses:
        return ""
    if len(clauses) == 1:
        return f"Checked: {clauses[0]}."
    return f"Checked: {'; '.join(clauses[:-1])}, and {clauses[-1]}."


def _delivery_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """One delivery: its state first, then seen against checked (VOICE-R11)."""
    now: datetime = ctx["now"]
    if data.get("exists") is None:
        return _lost_opening(data, now, f"So I do not know how issue {data.get('issue')} stands.")
    if not data.get("exists"):
        return _no_such_issue_say(data.get("issue"), data)
    issue = data.get("issue_object") or {}
    if _lost_details(data):
        return _lost_opening(data, now, f"So I do not know how {issue_phrase(issue)} stands.")
    sentences = _delivery_first_sentences(issue, now)
    sentences.extend(_seen_sentences(issue, now))
    sentences.extend(_delivery_checked_sentences(issue, now))
    sentences.extend(_delivery_needs_sentences(issue, opts))
    return " ".join(sentences)


def _seen_sentences(issue: dict[str, Any], now: datetime) -> list[str]:
    """What was last seen of a running or quiet delivery (VOICE-R11)."""
    if issue.get("state") not in ("running", "quiet"):
        return []
    latest = (issue.get("rows") or {}).get("latest") or {}
    spoken = _clean_spoken(str(latest.get("spoken") or ""))
    if latest.get("at") and spoken:
        return [f"Seen: {spoken} {_ago(now, latest.get('at'))}."]
    return ["Seen: there is no sign of life yet."]


def _delivery_checked_sentences(issue: dict[str, Any], now: datetime) -> list[str]:
    """What dev-org checked on a delivery that has had an attempt.

    A running or quiet delivery always says "Checked:", in words when
    nothing is checked yet, so what was seen is never left alone (VOICE-R11, R13).
    """
    live = issue.get("state") in ("running", "quiet")
    if issue.get("attempt") is None and not live:
        return []
    checked = _checked_sentence(issue, now, skip_pr=issue.get("state") in ("checking", "done"))
    if not checked and live:
        checked = "Checked: nothing yet."
    return [checked] if checked else []


def _delivery_needs_sentences(issue: dict[str, Any], opts: _Opts) -> list[str]:
    """How a delivery's need, if any, is answered, last."""
    needs = issue.get("needs") or {}
    kind = needs.get("kind")
    if kind == "question":
        sentences: list[str] = []
        if not opts.drop_quotes:
            sentences.append(quote_text(str(needs.get("asks") or "")))
        sentences.append("You can answer by voice.")
        return sentences
    if kind in ("split", "approval", "stopped"):
        item = {"needs": needs, "issue": issue.get("issue")}
        terminal = _terminal_sentence(item)
        return [terminal] if terminal else []
    return ["It does not need you."]


def _next_count_phrases(data: dict[str, Any]) -> list[str]:
    """The other open issues counted once each, by their state (VOICE-E6)."""
    counts = data.get("counts") or {}
    phrases: list[str] = []
    for key, word in (
        ("running", "running"),
        ("checking", "checking"),
        ("ready", "ready"),
        ("waiting", "waiting"),
    ):
        amount = counts.get(key)
        if amount:
            phrases.append(_is_are(amount, word))
    if counts.get("failed"):
        amount = counts["failed"]
        phrases.append(f"{amount} {'has' if amount == 1 else 'have'} failed")
    if counts.get("needs_you"):
        amount = counts["needs_you"]
        phrases.append(f"{amount} {'needs' if amount == 1 else 'need'} you")
    return phrases


def _next_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """What is next and why, then the rest counted (VOICE-E6)."""
    now: datetime = ctx["now"]
    del opts
    if _lost_details(data):
        return _lost_opening(data, now, "So I do not know what is next.")
    pick = data.get("pick_issue")
    if not pick:
        return "Nothing is next: no issue is ready. An issue must be marked ready on the board first."
    sentences = [f"Next is {issue_phrase(pick)}."]
    sentences.extend(_next_why_sentences(data, pick))
    loop_sentence = _NEXT_LOOP_SENTENCES.get(str((data.get("loop") or {}).get("state")))
    if loop_sentence:
        sentences.append(loop_sentence)
    phrases = _next_count_phrases(data)
    if phrases:
        sentences.append(f"Of the other open issues, {_join(phrases)}.")
    return " ".join(sentences)


_NEXT_LOOP_SENTENCES = {
    "stopped": "The loop is stopped, so nothing will be picked until it starts again.",
    "paused": "The loop is paused, so nothing will be picked while it is paused.",
    "lost": "The loop is not running, so nothing will be picked until it starts again.",
}


def _next_why_sentences(data: dict[str, Any], pick: dict[str, Any]) -> list[str]:
    """Why the picked issue is next, when the answer says why (VOICE-E6)."""
    why_kind = data.get("why_kind")
    if why_kind == "only_ready":
        return ["Why: it is the only ready issue."]
    if why_kind == "highest_priority":
        return [f"Why: it has the highest priority of {data.get('ready_count')} ready issues."]
    if why_kind == "lowest_number":
        priority = pick.get("priority")
        band = f" with priority {priority}" if priority is not None else ""
        return [f"Why: it is the lowest number of {data.get('tied_count')} ready issues{band}."]
    return []


def _recap_display_phrase(detail: dict[str, Any]) -> str:
    """One worked-on issue counted in a recap, by state and kind."""
    state = detail.get("state")
    kind = (detail.get("needs") or {}).get("kind")
    if state == "needs you" and kind == "question":
        return "asked a question"
    if state == "needs you":
        return "is stopped"
    if state == "partial":
        return "is partial"
    if state == "failed":
        return "has failed"
    if state == "quiet":
        return "is quiet"
    return f"is {state}"


def _count_phrase(amount: int, phrase: str) -> str:
    """``1 is done`` or ``2 are done`` for a recap count."""
    if phrase.startswith(("asked", "has")):
        verb_phrase = phrase
        return (
            f"{amount} {verb_phrase}" if amount == 1 else f"{amount} {verb_phrase.replace('has', 'have', 1)}"
        )
    word = phrase.removeprefix("is ")
    return _is_are(amount, word)


def _recap_needs_sentence(data: dict[str, Any], opts: _Opts) -> str:
    """The needs of a recap, named last with their kind (VOICE-E7)."""
    items = data.get("needs_items") or []
    if not items:
        return ""
    articles = {"split": "a split", "question": "a question", "approval": "an approval", "stopped": "stopped"}
    phrases = []
    for item in items[: opts.max_needs]:
        kind = item.get("kind")
        phrases.append(f"{issue_phrase(item)}, {articles.get(kind, 'a thing')}")
    text = "; ".join(phrases)
    if len(items) > opts.max_needs:
        text += f", and {len(items) - opts.max_needs} more"
    return f"Needs you: {text}."


def _recap_first_sentences(data: dict[str, Any], now: datetime, details: list[dict[str, Any]]) -> list[str]:
    """The first sentences of a recap: the period, its count and its needs."""
    period = data.get("period") or "today"
    count = len(details)
    needs_count = data.get("needs_you_count")
    needs = needs_words(needs_count) + " now" if needs_count else "nothing needs you"
    if count == 0:
        return _recap_idle_sentences(data, now, needs)
    noun = "issue" if count == 1 else "issues"
    if period == "today":
        return [f"Today dev-org has worked on {count} {noun}, and {needs}."]
    lead = {"night": "Last night", "yesterday": "Yesterday"}.get(str(period), "Today")
    return [f"{lead} dev-org worked on {count} {noun}, and {needs}."]


def _recap_idle_sentences(data: dict[str, Any], now: datetime, needs: str) -> list[str]:
    """The first sentences of a recap of a period with no issue worked on."""
    period = data.get("period") or "today"
    if period == "night":
        return [
            f"Last night dev-org did nothing, and {needs}.",
            "The loop was not running, and the log holds nothing from those hours.",
        ]
    if period == "today":
        loop_words = _loop_state_words(data.get("loop") or {}, now)
        ready_tail = ", and no issue is ready" if data.get("ready_count") == 0 else ""
        return [f"Today dev-org has worked on no issue, and {needs}.", f"{loop_words}{ready_tail}."]
    lead = {"yesterday": "Yesterday"}.get(str(period), "Today")
    return [f"{lead} dev-org worked on 0 issues, and {needs}."]


def _recap_follow_sentences(data: dict[str, Any], details: list[dict[str, Any]]) -> list[str]:
    """The counts, done and failed of a recap that worked on something."""
    if not details:
        return []
    grouped: dict[str, int] = {}
    for detail in details:
        phrase = _recap_display_phrase(detail)
        grouped[phrase] = grouped.get(phrase, 0) + 1
    phrases = [_count_phrase(amount, phrase) for phrase, amount in grouped.items()]
    sentences = [f"Of the {len(details)}: {_join(phrases)}."]
    sentences.extend(_recap_done_sentences(data))
    sentences.append(_recap_failed_sentence(data))
    return sentences


def _recap_done_sentences(data: dict[str, Any]) -> list[str]:
    """The issues a recap names as done, if any."""
    done = data.get("done_details") or []
    if not done:
        return []
    return [f"Done: {_join([issue_phrase(item) for item in done])}."]


def _recap_failed_sentence(data: dict[str, Any]) -> str:
    """The issues a recap names as failed, or that nothing failed."""
    failed = data.get("failed") or []
    if not failed:
        return "Nothing failed."
    short_names = data.get("short_names") or {}
    names = [issue_phrase(number, short_names.get(str(number))) for number in failed]
    return f"Failed: {_join(names)}."


def _recap_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """A day, a night or yesterday: what was worked on, then the needs (VOICE-E7)."""
    now: datetime = ctx["now"]
    if _lost_details(data):
        return _lost_opening(data, now, "So I do not know what happened.")
    details = data.get("worked_on_details") or []
    sentences = _recap_first_sentences(data, now, details)
    sentences.extend(_recap_follow_sentences(data, details))
    needs_sentence = _recap_needs_sentence(data, opts)
    if needs_sentence:
        sentences.append(needs_sentence)
    return " ".join(sentences)
