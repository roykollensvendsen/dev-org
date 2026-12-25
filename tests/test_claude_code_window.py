"""Claude Code's spending window is kept apart from its adapter (issue #3129).

These tests drive the window bookkeeping directly, without building an
adapter: a cost older than the window is not counted, an unreadable ledger
line is skipped, a spent budget is refused with the words the adapter has
always used, and no budget means no refusal.
"""

from __future__ import annotations

import pathlib
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.agents.claude_code import adapter as claude_code_adapter
from dev_org.agents.claude_code_window import CLAUDE_CODE_WINDOW, SpendingWindow
from dev_org.agents.protocol import EngineError

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _window(ledger: pathlib.Path, budget: float | None = 1.0) -> SpendingWindow:
    return SpendingWindow(budget=budget, ledger=ledger, now=lambda: NOW)


def _line(hours_ago: float, usd: float) -> str:
    return f"{(NOW - timedelta(hours=hours_ago)).isoformat()} {usd:.4f}\n"


def test_the_adapter_holds_no_ledger_code() -> None:
    """The adapter only calls the window; it never reads, sums or writes the ledger itself."""
    source = pathlib.Path(claude_code_adapter.__file__).read_text(encoding="utf-8")
    for ledger_code in ("read_text(", '.open("a"', "fromisoformat", "timedelta", "budget for this"):
        assert ledger_code not in source, ledger_code
    assert "SpendingWindow(" in source


def test_a_cost_older_than_the_window_is_not_counted(tmp_path: pathlib.Path) -> None:
    """Only the costs inside the last five hours count towards the budget."""
    ledger = tmp_path / "spend.log"
    ledger.write_text(_line(6, 3.0) + _line(1, 0.25), encoding="utf-8")
    assert [spend.usd for spend in _window(ledger).spends()] == [0.25]
    _window(ledger).refuse_if_spent()  # 0.25 of 1.00 spent: room left


def test_an_unreadable_line_is_skipped(tmp_path: pathlib.Path) -> None:
    """A line that is not a time and a cost is passed over; the rest still count."""
    ledger = tmp_path / "spend.log"
    ledger.write_text("not a line\n" + _line(1, 0.4) + "2026-12-13T11:00:00+00:00 lots\n", encoding="utf-8")
    assert [spend.usd for spend in _window(ledger).spends()] == [0.4]


def test_a_spent_budget_is_refused_with_todays_words(tmp_path: pathlib.Path) -> None:
    """A window whose recorded cost reaches the budget refuses the delivery as before."""
    ledger = tmp_path / "spend.log"
    ledger.write_text(_line(1, 1.2), encoding="utf-8")
    expected = "refused: the claude-code budget for this 5-hour window is spent (1.20/1.00 USD)"
    with pytest.raises(EngineError) as refused:
        _window(ledger).refuse_if_spent()
    assert str(refused.value) == expected


def test_no_budget_means_no_refusal(tmp_path: pathlib.Path) -> None:
    """Without a budget in the settings, however much was spent, nothing is refused."""
    ledger = tmp_path / "spend.log"
    ledger.write_text(_line(1, 99.0), encoding="utf-8")
    _window(ledger, budget=None).refuse_if_spent()


def test_a_cost_is_recorded_for_the_next_delivery(tmp_path: pathlib.Path) -> None:
    """A delivery's cost is appended in the ledger's own format; a zero cost is not."""
    ledger = tmp_path / "state" / "spend.log"
    _window(ledger).record(0.0)
    assert not ledger.exists()
    _window(ledger).record(0.5)
    assert ledger.read_text(encoding="utf-8") == f"{NOW.isoformat()} 0.5000\n"
    assert CLAUDE_CODE_WINDOW == 5 * 60 * 60
