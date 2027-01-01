"""Name a pull request that waits too long for the likeness check (issue #3798).

On 24 December PR #3771 waited 35 minutes for a person to compare its view
with the demo, and nobody was told. The merge pass now notes when each PR
began to wait, and once the wait passes :data:`LIKENESS_LIMIT` it writes one
``flow.stalled`` record. The Needs you list shows that record as a row with
the PR number and the view file. When the wait ends, ``flow.unstalled``
takes the row away again.

The memory holds ``<since>`` per PR, and ``<since>|<subject>`` once the row is out.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Container, MutableMapping

    from dev_org.core.merge.steps.merge import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: How long a PR may wait for the likeness check before the owner is told.
LIKENESS_LIMIT = timedelta(minutes=20)
#: The stall rule the Needs you list shows the row under.
LIKENESS_RULE = "likeness-waits"


def likeness_subject(pr: PullRequest) -> str:
    """The Needs you row's subject: the PR number and the view file it touches."""
    return f"PR #{pr.number} {pr.likeness_file}".rstrip()


def note_likeness_wait(
    waits: MutableMapping[str, str], pr: PullRequest, now: datetime, record: Record
) -> None:
    """Remember when ``pr`` began to wait; tell the owner once the wait passes the limit."""
    since_text, _, told = waits.get(pr.number, "").partition("|")  # told: the row's subject
    if not since_text:
        waits[pr.number] = now.isoformat()
        return
    if told or now - datetime.fromisoformat(since_text) < LIKENESS_LIMIT:
        return
    minutes = int((now - datetime.fromisoformat(since_text)).total_seconds() // 60)
    payload: dict[str, object] = {
        "rule": LIKENESS_RULE,
        "subject": likeness_subject(pr),
        "pr": pr.number,
        "file": pr.likeness_file,
        "age_seconds": minutes * 60,
        "reason": f"waits {minutes} min for a person to compare {likeness_subject(pr)} with the demo",
    }
    record("flow.stalled", payload, f"PR #{pr.number} has waited {minutes} min for the likeness check")
    waits[pr.number] = f"{since_text}|{likeness_subject(pr)}"


def forget_likeness_waits(waits: MutableMapping[str, str], waiting: Container[str], record: Record) -> None:
    """Forget each PR not in ``waiting``; take its Needs you row away when it had one."""
    for number in [n for n in waits if n not in waiting]:
        subject = waits.pop(number).partition("|")[2]
        if subject:
            payload: dict[str, object] = {"rule": LIKENESS_RULE, "subject": subject}
            record("flow.unstalled", payload, f"PR #{number} no longer waits for the likeness check")
