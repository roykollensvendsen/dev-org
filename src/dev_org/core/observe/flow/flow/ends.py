"""One finished attempt, read from the trace (issue #3128).

The trace (``follow.jsonl``) writes one ``delivery.ended`` event when an
attempt ends. This module reads such a record into an :class:`End`: the
issue, the attempt, when it ended, how, and the verdict on its criteria. It
only reads; judging what went wrong is ``diagnosis.py``'s job, and
``core/issue_diagnosis.py`` reads ends through the same names.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from dev_org.model.results.verdicts import SKIPPED_HERE, VerdictKind

#: How dev-org ends a delivery whose issue closed or merged meanwhile (issue
#: #1409). dev-org stopped it, not the engine, so it is no early-stop lesson
#: either (issue #2638).
_DONE_ELSEWHERE = re.compile(r"^no new PR for issue #.+; the work stays on its branch$")

#: Each evidence line's opening word and the verdict it names; skipped-here is its own (issue #1647).
_VERDICT_LABELS = (*((kind.label, kind.value) for kind in VerdictKind), (SKIPPED_HERE, "skipped-here"))


@dataclass(frozen=True)
class End:
    """One ``delivery.ended`` event, read once."""

    issue: int
    attempt: str
    at: datetime
    outcome: str
    reason: str
    pr: str | None
    verdict: str = ""
    why: tuple[str, ...] = ()


def verdict(payload: Mapping[str, object]) -> tuple[str, tuple[str, ...]]:
    """The verdict kind that refused the attempt's criteria, and each reason given.

    ``delivery.ended`` lists the criteria left unchecked with the evidence
    line saying why (issue #1117); a refusal with a reason is a verdict, not
    an engine that stopped early (issue #1291).
    """
    reasons = _unchecked_reasons(payload.get("unchecked_criteria"))
    if not reasons:
        return "", ()
    kinds = Counter(_verdict_of(why) for why in reasons)
    return kinds.most_common(1)[0][0].replace("_", "-"), reasons


def _unchecked_reasons(items: object) -> tuple[str, ...]:
    """The non-empty reason given for each unchecked criterion; anything not a list of mappings gives none."""
    entries = items if isinstance(items, list) else []
    reasons = (str(item.get("why") or "").strip() for item in entries if isinstance(item, Mapping))
    return tuple(why for why in reasons if why)


def _verdict_of(why: str) -> str:
    """The verdict a reason line opens with, or ``unchecked`` when it opens with none."""
    return next((value for label, value in _VERDICT_LABELS if why.startswith(label)), "unchecked")


def moment_of(record: Mapping[str, object]) -> datetime | None:
    """When a trace record happened, or None when its time does not read."""
    try:
        return datetime.fromisoformat(str(record.get("occurred_at") or ""))
    except ValueError:
        return None


def payload_of(record: Mapping[str, object]) -> Mapping[str, object]:
    """A trace record's payload; anything not a mapping reads as empty."""
    value = record.get("payload")
    return value if isinstance(value, Mapping) else {}


def issue_of(record: Mapping[str, object]) -> int | None:
    """The issue number a trace record names, or None when it names none."""
    payload = payload_of(record)
    for raw in (payload.get("external_id"), payload.get("issue"), record.get("task_id")):
        digits = re.sub(r"\D", "", str(raw or ""))
        if digits:
            return int(digits)
    return None


def outcome(payload: Mapping[str, object]) -> str:
    """How an attempt ended: ``ready``, ``draft``, ``not-started``, ``done-elsewhere`` or ``no-pr``."""
    if payload.get("step") == "start":
        return "not-started"
    if _DONE_ELSEWHERE.search(str(payload.get("reason") or "")):
        return "done-elsewhere"
    if payload.get("pr_opened") and not payload.get("draft") and not payload.get("partial"):
        return "ready"
    if payload.get("pr_opened"):
        return "draft"
    return "no-pr"


def end_of(record: Mapping[str, object]) -> End | None:
    """The finished attempt a ``delivery.ended`` record describes, or None without an issue or a time."""
    issue, at = issue_of(record), moment_of(record)
    if issue is None or at is None:
        return None
    payload = payload_of(record)
    attempt = str(record.get("attempt_id") or payload.get("attempt_id") or "")
    pr = payload.get("pr")
    reason = str(payload.get("reason") or "")
    return End(issue, attempt, at, outcome(payload), reason, str(pr) if pr else None, *verdict(payload))


__all__ = ["End", "end_of", "issue_of", "moment_of", "outcome", "payload_of", "verdict"]
