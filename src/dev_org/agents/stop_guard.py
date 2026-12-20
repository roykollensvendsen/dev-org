"""Keep a Claude Code delivery going until its criteria are proven (issue #1145).

On 16 December most drafts were not out of time: Claude Code ended its own
session after one step and reported the issue as only partly done, with most
of its budget left. The ``Stop`` hook here (the Agent SDK's hook that runs
when the model tries to end its turn) sends the engine on while a criterion
has no evidence in ``.devorg/report.json`` and more than five minutes are left.
A stop that added no commit is sent on once, since an attempt that ends
seconds after it starts has made none yet (issue #1488); a second such stop
may end, so a stuck engine is never held in a loop. While less than half
the engine's time is used, such a stop is sent on up to three times, since
an attempt that found its work already done ended as a draft at 8 of 22
minutes (issue #1639). A turn whose mandate lists no criteria, such as the
rebase hand-back, is sent on once when it stops early with no commit, since
one ended after 111 of 1320 seconds with nothing done (issue #1782). A
criterion counts as proven only when its ``path::test`` names a test that is
in the workspace, since one attempt wrote its report and ended at 280 of 1320
seconds (issue #2082).
"""

from __future__ import annotations

import json
import pathlib
import re
import time
from typing import TYPE_CHECKING, Final

from claude_agent_sdk import HookMatcher

from dev_org.agents.protocol import EngineError

if TYPE_CHECKING:
    from collections.abc import Callable

    from claude_agent_sdk.types import HookContext, HookEvent, HookInput, HookJSONOutput

#: Below this much engine time left, a stop is always allowed: finishing the
#: report and leaving a clean tree matters more than one more step.
MIN_LEFT_S: Final = 300.0

#: How many stops in a row with no new commit are sent on while the attempt
#: has used less than half its time (issue #1639).
EARLY_REPEATS: Final = 3

#: An acceptance criterion's line in an issue body: ``- [ ] 1. ...``.
_CRITERION = re.compile(r"^\s*[-*]\s*\[[ xX]\]\s*(\d+)\.", re.MULTILINE)

#: The engine budget as the delivery writes it: ``1289s``.
_BUDGET = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*s\s*$")


def criteria_numbers(mandate: str) -> list[str]:
    """The numbers of the acceptance criteria the mandate lists, in order."""
    return list(dict.fromkeys(_CRITERION.findall(mandate)))


def budget_seconds(budget: str) -> float | None:
    """The engine's time in seconds from a budget such as ``1289s``, or None."""
    match = _BUDGET.match(budget)
    return float(match.group(1)) if match else None


def open_criteria(workspace: str, numbers: list[str]) -> list[str]:
    """The criteria with no evidence in the workspace's report (all, without one)."""
    try:
        report = json.loads((pathlib.Path(workspace) / ".devorg" / "report.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return list(numbers)
    criteria = report.get("criteria") if isinstance(report, dict) else None
    if not isinstance(criteria, dict):
        return list(numbers)
    return [n for n in numbers if not proven(workspace, criteria.get(n))]


def proven(workspace: str, evidence: object) -> bool:
    """Whether one criterion's evidence names a test that is really there (issue #2082).

    An attempt ended at 280 of 1320 seconds once its report was written, so a
    report alone no longer counts: evidence of the form ``path::test`` holds
    only when that file is in the workspace and defines that test.
    """
    if not isinstance(evidence, str) or not evidence.strip():
        return False
    path, sep, rest = evidence.strip().partition("::")
    if not sep:
        return True  # not a test reference: the delivery's own check judges it
    name = rest.rsplit("::", 1)[-1].split("[", 1)[0].strip()
    try:
        text = (pathlib.Path(workspace) / path.strip()).read_text(encoding="utf-8")
    except OSError, ValueError:
        return False
    return bool(name) and re.search(rf"\bdef {re.escape(name)}\b", text) is not None


class StopGuard:
    """Decide whether one delivery session may end its turn.

    The guard remembers the head commit at the last stop (or at the start).
    A stop that added no commit since then is blocked only once: the next
    stop at the same commit is allowed, so an engine that is truly stuck is
    never held in a loop, while one that stops seconds after it starts is
    still told to continue (issue #1488).
    """

    def __init__(
        self,
        *,
        workspace: str,
        criteria: list[str],
        deadline: float | None,
        head: Callable[[str], str],
        budget_s: float | None = None,
    ) -> None:
        """Hold the delivery's facts; ``deadline`` is on :func:`time.monotonic`'s clock."""
        self.workspace = workspace
        self.criteria = criteria
        self.deadline = deadline
        self.head = head
        self.budget_s = budget_s
        self.last_head = self._head()
        self.blocked_at: str | None = None  # the head at the last blocked stop
        self.repeats = 0  # blocked stops in a row at that same head

    @classmethod
    def for_delivery(
        cls, *, mandate: str, budget: str, workspace: str, head: Callable[[str], str]
    ) -> StopGuard:
        """The guard for one delivery, read from its mandate and budget."""
        seconds = budget_seconds(budget)
        deadline = None if seconds is None else time.monotonic() + seconds
        return cls(
            workspace=workspace,
            criteria=criteria_numbers(mandate),
            deadline=deadline,
            head=head,
            budget_s=seconds,
        )

    def _head(self) -> str:
        """The workspace's head commit, or an empty string when it cannot be read."""
        try:
            return self.head(self.workspace)
        except EngineError, OSError:  # an unreadable head only lets the session end
            return ""

    def _early(self, left: float) -> bool:
        """Whether the attempt has used less than half its engine time."""
        return self.budget_s is not None and left > self.budget_s / 2

    def block_reason(self) -> str | None:
        """Why the stop is blocked, or None when the session may end."""
        head, previous = self._head(), self.last_head
        self.last_head = head
        if self.deadline is None:
            return None
        left = self.deadline - time.monotonic()
        if not self.criteria:
            return self._uncounted_reason(head, previous, left)
        stalled = head == previous and self.blocked_at == head
        if stalled and not (self._early(left) and self.repeats < EARLY_REPEATS):
            return None  # told already and nothing moved: let it end
        missing = open_criteria(self.workspace, self.criteria)
        if not missing or left <= MIN_LEFT_S:
            return None
        self.repeats = self.repeats + 1 if stalled else 0
        self.blocked_at = head
        if stalled:
            return (
                f"You stopped again with no new commit, but criteria {', '.join(missing)} "
                f"have no evidence in `.devorg/report.json` and about {int(left // 60)} "
                "minutes are left, well over half your time. If the change is already "
                "on the branch, prove each criterion with a test, commit it, and write "
                "the report; otherwise take the next open criterion."
            )
        return (
            f"Acceptance criteria {', '.join(missing)} still have no evidence in "
            "`.devorg/report.json` that names a test present in the workspace, and "
            f"about {int(left // 60)} minutes are left. "
            "The whole issue is the goal of this session: take the next open "
            "criterion, commit each small step, and update the report as each "
            "criterion is proven."
        )

    def _uncounted_reason(self, head: str, previous: str, left: float) -> str | None:
        """Why a turn with no numbered criteria may not end yet, or None (issue #1782).

        A turn such as the rebase hand-back lists no criteria, so nothing in the
        report can show it done. Once, while it has used less than half its
        time and added no commit, it is told to check its work and continue.
        """
        if head != previous or self.blocked_at is not None or not self._early(left):
            return None
        self.blocked_at = head
        return (
            f"You stopped with no new commit and about {int(left // 60)} minutes left, "
            "well over half your time. Check the task again: if work remains, do it "
            "and commit it; if nothing is needed, say exactly why and stop."
        )

    async def on_stop(
        self, _input: HookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        """The ``Stop`` hook: block with the reason, or let the session end."""
        reason = self.block_reason()
        return {} if reason is None else {"decision": "block", "reason": reason}

    def hooks(self) -> dict[HookEvent, list[HookMatcher]]:
        """The SDK hook table that runs this guard on every stop."""
        return {"Stop": [HookMatcher(hooks=[self.on_stop])]}
