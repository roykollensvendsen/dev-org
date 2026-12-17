"""The loop's round turns waiting drafts ready on a green CI (issue #1264).

Issue #1199 wrote the policy (:mod:`dev_org.core.ready_on_ci`) but nothing
called it. This module wires it in two places. When a delivery ends on a
draft whose local run failed only on tests outside its own change, while
every criterion has a passing named test, the draft is kept with the reason
:data:`~dev_org.core.ready_on_ci.WAITING_ON_CI` and remembered here. Each
loop round then looks at every waiting draft once: a green CI turns it
ready, a red CI keeps it a draft and forgets it, a running CI keeps it
waiting.

The waiting drafts are kept in a file in the state folder (issue #1272): the
loop restarts gracefully after most merges, and a register held only in
memory forgot every draft registered before the restart.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict
from typing import TYPE_CHECKING

from dev_org.core import ready_on_ci
from dev_org.core.lifecycle import OUTCOME_FAILED
from dev_org.core.verdicts import SKIPPED_HERE
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from dev_org.core.lifecycle import AttemptOutcome

#: The reason a draft carries when its checks failed and it does not wait on CI.
CHECKS_FAILED = "checks failed"

#: The event each look at a waiting draft writes, so the round is seen running (issue #1272).
LOOK_EVENT = "delivery.waiting_on_ci"


class WaitingDrafts:
    """The drafts waiting on CI, shared by the delivery lanes and the loop.

    They are kept in ``path`` (the state folder's file when None), so a
    restarted loop reads back every draft registered before it stopped.
    """

    def __init__(self, path: Path | None = None) -> None:
        """Keep the drafts in ``path``, or in the state folder's file."""
        self._lock = threading.Lock()
        self._path = path

    def _file(self) -> Path:
        return self._path if self._path is not None else forms.waiting_on_ci_path()

    def _read(self) -> dict[str, ready_on_ci.WaitingDraft]:
        try:
            raw = json.loads(self._file().read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        drafts: dict[str, ready_on_ci.WaitingDraft] = {}
        for item in raw if isinstance(raw, list) else []:
            try:
                item["local_failures"] = tuple(item.get("local_failures") or ())
                draft = ready_on_ci.WaitingDraft(**item)
            except TypeError, AttributeError:
                continue
            drafts[draft.pr] = draft
        return drafts

    def _write(self, drafts: dict[str, ready_on_ci.WaitingDraft]) -> None:
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [asdict(draft) | {"criteria": dict(draft.criteria)} for draft in drafts.values()]
        spare = path.with_suffix(".tmp")
        spare.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        spare.replace(path)

    def add(self, draft: ready_on_ci.WaitingDraft) -> None:
        """Remember ``draft``; a later attempt on the same pull request replaces it."""
        with self._lock:
            drafts = self._read()
            drafts[draft.pr] = draft
            self._write(drafts)

    def drop(self, pr: str) -> None:
        """Forget the draft on pull request ``pr``."""
        with self._lock:
            drafts = self._read()
            if drafts.pop(pr, None) is not None:
                self._write(drafts)

    def get(self, pr: str) -> ready_on_ci.WaitingDraft | None:
        """The draft waiting on pull request ``pr``, if any."""
        with self._lock:
            return self._read().get(str(pr))

    def all(self) -> tuple[ready_on_ci.WaitingDraft, ...]:
        """Every draft waiting now."""
        with self._lock:
            return tuple(self._read().values())


#: The one register this process keeps.
WAITING = WaitingDrafts()


def _test_path(name: str) -> str:
    return name.split("::", 1)[0]


def _proven(item: object) -> bool:
    """A criterion its named test passed: ``Checked``, or ``Claimed`` when the checks failed (issue #1272).

    A red local run turns every ``Checked`` into ``Claimed``, so counting only
    the ticked ones meant no draft ever waited on CI.
    """
    line = str(getattr(item, "evidence", ""))
    return bool(getattr(item, "ticked", False)) or line.startswith(("Claimed:", SKIPPED_HERE))


def _skipped_here_only(outcome: AttemptOutcome) -> bool:
    """A failed outcome whose every unticked criterion is a test this machine skipped (issue #1289).

    Its local checks may well have passed, since a skip fails nothing; CI,
    which runs the test, decides it like a ``Claimed`` one.
    """
    unticked = [item for item in outcome.evidence if not item.ticked]
    return (
        outcome.kind == OUTCOME_FAILED
        and bool(unticked)
        and all(item.evidence.startswith(SKIPPED_HERE) for item in unticked)
    )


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
    if pr:
        WAITING.drop(str(pr))  # this attempt decides afresh whether the draft waits
    if not outcome.checks_failed and not _skipped_here_only(outcome):
        return outcome.kind
    named = {str(item.n): criteria.get(str(item.n)) if _proven(item) else None for item in outcome.evidence}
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
    """One round's look at every waiting draft; only a draft still waiting is kept.

    Each look writes :data:`LOOK_EVENT` with the pull request and its head
    first, so the supervisor sees the step running (issue #1272).
    """
    drafts = register.all()
    for draft in drafts:
        emit(LOOK_EVENT, {"pr": draft.pr, "head": draft.head})
    outcomes = ready_on_ci.look_all(gateway, drafts, emit)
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
