"""Release an issue whose delivery this run left no open pull request (issue #5186).

The loop keeps every issue it delivered in ``_started`` so it is not picked
twice while its pull request waits. On 27 December sixteen issues sat there
with no open pull request: one delivery ended with an empty diff, another's
pull request was closed as partial. They waited for a loop restart while the
lanes stood idle. Here each such issue is released for a retry after the
usual hold, and one whose delivery was empty twice in the run is parked.

The delivery's own result says which pull request it opened. The board alone
cannot: a board read just before the delivery ended does not show it yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.board.loop.unpicked_reason import empty_reason, waits_for_pr_reason

if TYPE_CHECKING:
    from collections.abc import Collection

    from dev_org.model.board.board import BoardIssue

#: Deliveries in one run that opened no pull request before the issue is parked.
EMPTY_DELIVERIES_PARK = 2
#: Looks in a row the board may leave out a pull request a delivery opened before
#: it counts as closed: it was then closed before any look could see it.
UNSEEN_LOOKS = 10


@dataclass
class WithoutPr:
    """The issues one look released or parked, each with the words for its event."""

    released: list[tuple[BoardIssue, str]] = field(default_factory=list)
    parked: list[tuple[BoardIssue, str]] = field(default_factory=list)


@dataclass
class _Ended:
    """How an issue's last delivery ended, and what the board has shown since."""

    pr: str
    shown: bool = False
    unseen: int = 0
    parked: bool = False

    def waits(self, *, has_open_pr: bool) -> bool:
        """Note what this look's board shows; whether there is still a pull request to wait for."""
        if has_open_pr:
            self.shown = True
            return True
        if self.shown or not self.pr:
            return False
        self.unseen += 1
        return self.unseen < UNSEEN_LOOKS


class DeliveredPrs:
    """The pull request each delivered issue waits for, and the deliveries that opened none."""

    def __init__(self) -> None:
        """Start with no delivery ended."""
        self._ended: dict[str, _Ended] = {}
        self._empty: dict[str, int] = {}

    def picked(self, key: str) -> None:
        """Forget how the last delivery ended: a new one starts."""
        self._ended.pop(key, None)

    def ended(self, key: str, result: object) -> None:
        """Remember the pull request a delivery's result names, or that it names none."""
        pr = result.get("pr") if isinstance(result, dict) else None
        self._ended[key] = _Ended(pr=str(pr or "").lstrip("#"))

    def look(
        self, issues: list[BoardIssue], *, started: Collection[str], running: Collection[str]
    ) -> WithoutPr:
        """Sort out each delivered issue that has no open pull request to wait for.

        A failed delivery never reaches :meth:`ended`, so the failure
        accounting alone decides about it.
        """
        decided = WithoutPr()
        for issue in issues:
            key = issue.external_id
            ended = self._ended.get(key)
            if ended is None or ended.parked or key in running or key not in started:
                continue
            if not ended.waits(has_open_pr=issue.has_open_pr):
                self._settle(issue, ended, decided)
        return decided

    def reason(self, key: str) -> str | None:
        """Why a delivered issue is not picked again, or None when no delivery of it ended."""
        ended = self._ended.get(key)
        if ended is None:
            return None
        if ended.parked:
            return empty_reason(self._empty[key])
        return waits_for_pr_reason(ended.pr, shown=ended.shown)

    def _settle(self, issue: BoardIssue, ended: _Ended, decided: WithoutPr) -> None:
        """Release the issue, or park it when this was its last allowed empty delivery."""
        key = issue.external_id
        if ended.pr or ended.shown:
            named = f"PR #{ended.pr}" if ended.pr else "pull request"
            decided.released.append((issue, f"its {named} is no longer open"))
            return
        self._empty[key] = self._empty.get(key, 0) + 1
        if self._empty[key] >= EMPTY_DELIVERIES_PARK:
            ended.parked = True
            decided.parked.append((issue, empty_reason(self._empty[key])))
            return
        decided.released.append((issue, "its delivery opened no pull request"))


__all__ = ["DeliveredPrs", "WithoutPr"]
