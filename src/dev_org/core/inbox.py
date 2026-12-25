"""An issue a stranger opens waits in the owner's inbox (epic #4283).

The epic's third outcome: an issue somebody opens on GitHub without being a
maintainer of the project must not reach a delivery lane until the owner has
seen it. A maintainer's issue is eligible as before. An outside issue sits in
the inbox — the selection skips it with the reason ``waits for the owner in
the inbox`` — until the owner accepts it (then it is eligible like any other)
or turns it down (then it is never picked). Each change of an issue's inbox
state is one journal record naming the issue, who decided and when.

The decisions come through contracts: who opened each issue, the project's
owner, and the past accept or turn-down decisions read from the journal. This
module holds the pure rules; it reads no board and runs no adapter.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core import maintainers
from dev_org.core.log import FileLogStore, LogRecord, make_record

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.core.board import BoardIssue
    from dev_org.core.maintainers import Maintainers

#: The standing of an outside issue that no one has decided on yet.
WAITING = "waiting"
#: The standing of an outside issue the owner accepted.
ACCEPTED = "accepted"
#: The standing of an outside issue the owner turned down.
TURNED_DOWN = "turned_down"

#: The decisions an owner may make about an outside issue.
DECISIONS = frozenset({ACCEPTED, TURNED_DOWN})

#: The reason the selection gives an outside issue that waits in the inbox.
INBOX_WAIT_REASON = "waits for the owner in the inbox"

#: The words each decision reads as on the log line.
_DECISION_WORDS = {ACCEPTED: "accepted", TURNED_DOWN: "turned down"}


def is_outside(author: str, repo: str, tables: Iterable[Maintainers]) -> bool:
    """Whether an issue opened by ``author`` is from outside the project.

    The project's maintainers are its owner and every module's owner; an
    author who is none of them opened the issue from outside.
    """
    return author not in maintainers.project_maintainers(repo, tables)


def standings(
    issues: Iterable[BoardIssue],
    *,
    openers: Mapping[str, str],
    repo: str,
    tables: Iterable[Maintainers],
    decisions: Mapping[str, str],
) -> dict[str, str]:
    """Each open issue's inbox standing, external id to ``waiting``/``accepted``/``turned_down``.

    ``openers`` names who opened each issue (external id to login); ``repo``
    is the project's ``owner/name``; ``decisions`` holds the owner's latest
    decision per issue. A maintainer's issue is not in the inbox at all. An
    outside issue with a decision carries that decision; one with none waits.
    """
    outside: dict[str, str] = {}
    for issue in issues:
        author = openers.get(issue.external_id)
        if author is not None and is_outside(author, repo, tables):
            outside[issue.external_id] = decisions.get(issue.external_id, WAITING)
    return outside


def decide(
    store: FileLogStore,
    *,
    project: str,
    issue: int,
    decision: str,
    decided_by: str,
) -> LogRecord:
    """Journal one change of an issue's inbox state, naming who decided and when.

    ``decision`` is ``accepted`` or ``turned_down``; ``decided_by`` names who
    decided (the owner). The record's ``occurred_at`` is when the decision was
    made, so the journal holds the issue, who decided and when in one record.
    """
    word = _DECISION_WORDS.get(decision, decision)
    record = make_record(
        "inbox.decided",
        project,
        {"decision": decision, "decided_by": decided_by},
        issue=issue,
        text=f"{word}, by {decided_by}",
    )
    return store.append(record)


__all__ = [
    "ACCEPTED",
    "DECISIONS",
    "INBOX_WAIT_REASON",
    "TURNED_DOWN",
    "WAITING",
    "decide",
    "is_outside",
    "standings",
]