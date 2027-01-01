"""Name a green pull request that waits too long for a person under needs:human (issue #5704).

On 29 December PR #5642 fixed the red secret scan on main. It changed the
scan's own settings, so it was labelled ``needs:human`` at 04.40 and waited,
green, until 08.33. Nothing showed the wait. The merge pass now notes when
each held PR is first seen with green checks, and once the wait passes
:data:`HUMAN_LIMIT` it writes one ``flow.stalled`` record. When the label goes,
the PR closes or its checks are no longer green, ``flow.unstalled`` follows.

A PR held only for the likeness check is left to ``likeness_overdue``.
The memory holds ``<since>`` per PR, and ``<since>|<subject>`` once the row is out.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Container, MutableMapping

    from dev_org.core.merge.steps.merge import MergeStatus, PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: How long a green PR may wait for a person before the owner is told.
HUMAN_LIMIT = timedelta(minutes=20)
#: The stall rule the Needs you list shows the row under.
HUMAN_RULE = "human-waits"
#: GitHub's merge state when every required check passed and nothing conflicts.
GREEN = "clean"


def waits_for_human(pr: PullRequest, status: MergeStatus | None) -> bool:
    """Whether ``pr`` is held by needs:human, not for the likeness check, with green checks."""
    if not pr.is_held or pr.likeness_wait or status is None:
        return False
    return status.state == GREEN and not status.failed_checks


def human_subject(pr: PullRequest) -> str:
    """The Needs you row's subject: the PR number and its title."""
    return f"PR #{pr.number} {pr.title}".rstrip()


def note_human_wait(waits: MutableMapping[str, str], pr: PullRequest, now: datetime, record: Record) -> None:
    """Remember when ``pr`` began to wait; tell the owner once the wait passes the limit."""
    since_text, _, told = waits.get(pr.number, "").partition("|")  # told: the row's subject
    if not since_text:
        waits[pr.number] = now.isoformat()
        return
    waited = now - datetime.fromisoformat(since_text)
    if told or waited < HUMAN_LIMIT:
        return
    minutes = int(waited.total_seconds() // 60)
    subject = human_subject(pr)
    payload: dict[str, object] = {
        "rule": HUMAN_RULE,
        "subject": subject,
        "pr": pr.number,
        "title": pr.title,
        "age_seconds": minutes * 60,
        "reason": f"{subject} is green and has waited {minutes} min for a person under needs:human",
    }
    record("flow.stalled", payload, f"PR #{pr.number} has waited {minutes} min for a person")
    waits[pr.number] = f"{since_text}|{subject}"


def forget_human_waits(waits: MutableMapping[str, str], waiting: Container[str], record: Record) -> None:
    """Forget each PR not in ``waiting``; take its Needs you row away when it had one."""
    for number in [n for n in waits if n not in waiting]:
        subject = waits.pop(number).partition("|")[2]
        if subject:
            payload: dict[str, object] = {"rule": HUMAN_RULE, "subject": subject}
            record("flow.unstalled", payload, f"PR #{number} no longer waits for a person")
