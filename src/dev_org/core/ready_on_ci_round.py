"""The loop's round turns waiting drafts ready on a green CI (issue #1264).

Issue #1199 wrote the policy (:mod:`dev_org.core.ready_on_ci`) but nothing
called it. This module wires it in two places. When a delivery ends on a
draft whose local run failed only on tests outside its own change, while
every criterion has a passing named test, the draft is kept with the reason
:data:`~dev_org.core.ready_on_ci.WAITING_ON_CI` and remembered here. Each
loop round then looks at every waiting draft once: a green CI turns it
ready, a red CI keeps it a draft and forgets it, a running CI keeps it
waiting.

The waiting drafts live in this process, beside the lanes that deliver
them; a restarted loop forgets them and the next attempt retries as before.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from dev_org.core import ready_on_ci

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.core.lifecycle import AttemptOutcome

#: The reason a draft carries when its checks failed and it does not wait on CI.
CHECKS_FAILED = "checks failed"


class WaitingDrafts:
    """The drafts waiting on CI, shared by the delivery lanes and the loop."""

    def __init__(self) -> None:
        """Start with no draft waiting."""
        self._lock = threading.Lock()
        self._drafts: dict[str, ready_on_ci.WaitingDraft] = {}

    def add(self, draft: ready_on_ci.WaitingDraft) -> None:
        """Remember ``draft``; a later attempt on the same pull request replaces it."""
        with self._lock:
            self._drafts[draft.pr] = draft

    def drop(self, pr: str) -> None:
        """Forget the draft on pull request ``pr``."""
        with self._lock:
            self._drafts.pop(pr, None)

    def all(self) -> tuple[ready_on_ci.WaitingDraft, ...]:
        """Every draft waiting now."""
        with self._lock:
            return tuple(self._drafts.values())


#: The one register this process keeps.
WAITING = WaitingDrafts()


def _test_path(name: str) -> str:
    return name.split("::", 1)[0]


def draft_reason(
    outcome: AttemptOutcome,
    *,
    criteria: Mapping[str, str],
    failing_tests: list[str],
    changed: list[str],
    where: tuple[object, str, str],
) -> str:
    """The reason a draft is kept; a draft waiting on CI is remembered for the loop.

    The draft waits on CI only when its checks were the one failure, every
    criterion is checked by a named test, and no failing test lies in a file
    the change touched. ``where`` is the pull request, its head and the issue.
    """
    pr, head, external_id = where
    if not outcome.checks_failed:
        return outcome.kind
    named = {str(item.n): criteria.get(str(item.n)) if item.ticked else None for item in outcome.evidence}
    touched = set(changed)
    outside = all(_test_path(name) not in touched for name in failing_tests)
    reason = ready_on_ci.waiting_reason(criteria=named, local_run_passed=False, changed_files=tuple(changed))
    if reason is None or not outside or not pr:
        return CHECKS_FAILED
    number = external_id.rsplit("-", 1)[-1]
    WAITING.add(
        ready_on_ci.WaitingDraft(
            pr=str(pr),
            head=head,
            criteria={key: str(test) for key, test in named.items()},
            closing_line=f"Closes #{number}",
            local_failures=tuple(failing_tests),
        )
    )
    return reason


def look_round(
    gateway: object,
    emit: Callable[[str, dict[str, object]], None],
    register: WaitingDrafts = WAITING,
) -> dict[str, str]:
    """One round's look at every waiting draft; only a draft still waiting is kept."""
    outcomes = ready_on_ci.look_all(gateway, register.all(), emit)
    for pr, outcome in outcomes.items():
        if outcome != ready_on_ci.WAITING:
            register.drop(pr)
    return outcomes


def with_ready_on_ci(
    merge_pass: Callable[[], object] | None,
    gateway: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    register: WaitingDrafts = WAITING,
) -> Callable[[], object]:
    """The loop's merge step with the ready-on-CI look run first, so a draft turned ready may merge."""

    def _step() -> object:
        if register.all():
            look_round(gateway(), emit, register)
        return None if merge_pass is None else merge_pass()

    return _step
