"""Claude Code's spending window: what its deliveries cost in the last five hours.

The operator's Claude Code subscription spends money over time. Before a
delivery starts, dev-org sums the cost recorded in a small ledger over the
current window and refuses the delivery once the settings' budget for that
window is spent; after it ends, the delivery's own cost is appended
(t-GH-284, AC2). This bookkeeping has nothing to do with how the engine is
run, so it lives apart from the adapter (issue #3129).

The ledger holds one line per delivery: an ISO time, a space and the cost in
dollars.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: The rolling window whose budget the settings name (t-GH-284, AC2). The operator's
#: Claude Code subscription spends cost over time; a delivery refuses before it
#: starts once the latest five-hour window's recorded cost reaches the settings'
#: ``budget_per_window``. Fixed at five hours: the window itself is not a setting.
CLAUDE_CODE_WINDOW = 5 * 60 * 60


@dataclass(frozen=True)
class WindowSpend:
    """One delivery's measured cost, for the settings' five-hour window budget.

    ``usd`` is what the session reported spending (``total_cost_usd``),
    recorded against ``at`` (the moment the delivery ended).
    """

    at: datetime
    usd: float


@dataclass(frozen=True)
class SpendingWindow:
    """The ledger, the budget and the clock one delivery's window check reads.

    ``budget`` is the cost in dollars the settings allow in ``window_s``;
    ``None`` means no cap. ``ledger`` is where past deliveries' costs are
    recorded; ``None`` means nothing is recorded or read.
    """

    budget: float | None
    ledger: pathlib.Path | None
    now: Callable[[], datetime]
    window_s: int = CLAUDE_CODE_WINDOW

    def refuse_if_spent(self) -> None:
        """Refuse the delivery before it starts once the window's budget is spent.

        When a budget is named, the recorded cost of the deliveries already run
        in the current window is summed; if that reaches the budget there is
        nothing left of the operator's subscription to spend, so the delivery is
        refused with a clear message instead of running on overruns. No budget
        named means no cap: Claude Code runs as the settings allow.
        """
        if self.budget is None:
            return
        spent = sum(item.usd for item in self.spends())
        if spent >= self.budget:
            message = (
                f"refused: the claude-code budget for this {self.window_s // 3600}-hour "
                f"window is spent ({spent:.2f}/{self.budget:.2f} USD)"
            )
            raise EngineError(message)

    def spends(self) -> list[WindowSpend]:
        """The deliveries whose cost falls in the current window, with their cost."""
        if self.ledger is None:
            return []
        try:
            lines = self.ledger.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        cutoff = self.now() - timedelta(seconds=self.window_s)
        return [spend for spend in map(_parsed, lines) if spend is not None and spend.at >= cutoff]

    def record(self, usd: float) -> None:
        """Record one delivery's measured cost against the current time (best-effort).

        The cost is appended to the ledger so the next delivery in the same
        window sees it. Best-effort: an unwritable ledger never fails the
        delivery; it only means the window cap cannot be enforced from history.
        """
        if self.ledger is None or usd <= 0:
            return
        try:
            self.ledger.parent.mkdir(parents=True, exist_ok=True)
            with self.ledger.open("a", encoding="utf-8") as handle:
                handle.write(f"{self.now().isoformat()} {usd:.4f}\n")
        except OSError:
            return


def _parsed(line: str) -> WindowSpend | None:
    """One ledger line as a spend, or ``None`` when the line cannot be read."""
    iso, _, usd = line.partition(" ")
    try:
        return WindowSpend(at=datetime.fromisoformat(iso), usd=float(usd))
    except ValueError:
        return None


__all__ = ["CLAUDE_CODE_WINDOW", "SpendingWindow", "WindowSpend"]
