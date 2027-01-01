"""A healthy merge rate is not reported as a fall (t-GH-1166).

The figures each cycle measures are scripted, so the tests replay the
numbers the loop saw on 16 December exactly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import rate as flow_rate
from dev_org.core.observe.flow.flow.rate import FlowFigures

if TYPE_CHECKING:
    import pytest

#: The 24-hour baseline on 16 December: 2.4 merges an hour.
BASE = 2.4


def _figures(rate: float, share: float | None) -> FlowFigures:
    return FlowFigures(rate, share, BASE, 0.3)


def _replay(monkeypatch: pytest.MonkeyPatch, cycles: list[FlowFigures]) -> list[str]:
    """Run one watch cycle per scripted figure and return the events it wrote."""
    script = iter(cycles)
    monkeypatch.setattr(flow_rate, "measure", lambda _records, _now: next(script))
    events: list[str] = []
    watch = flow_rate.FlowWatch(
        read=list,
        emit=lambda kind, _payload: events.append(kind),
        now=lambda: datetime(2026, 12, 16, 12, 30, tzinfo=UTC),
    )
    for _ in cycles:
        watch.step()
    return events


def test_16_december_draft_share_on_the_line_with_healthy_merges_is_no_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cycles = [_figures(3.5, 0.52), _figures(3.5, 0.52), _figures(3.5, 0.50), _figures(3.5, 0.52)]
    assert not any(figures.low for figures in cycles)
    assert _replay(monkeypatch, cycles) == []


def test_drafts_over_half_count_when_merges_trail_the_baseline() -> None:
    assert _figures(2.0, 0.6).low
    assert not _figures(BASE, 0.6).low
    assert not _figures(2.0, 0.5).low


def test_a_real_fall_recovers_only_past_the_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    cycles = [
        _figures(1.0, 0.6),  # low
        _figures(1.0, 0.6),  # low twice: the fall is reported
        _figures(1.5, 0.3),  # no longer low, but merges at 0.62 of the baseline
        _figures(2.0, 0.45),  # merges back, drafts not yet under 0.4
        _figures(2.0, 0.35),  # both clear of the line: recovered
        _figures(3.5, 0.52),  # the 16 December share on the line afterwards
        _figures(3.5, 0.52),
    ]
    assert _replay(monkeypatch, cycles) == [flow_rate.DROPPED, flow_rate.RECOVERED]


def test_a_value_on_the_line_does_not_flip_the_state(monkeypatch: pytest.MonkeyPatch) -> None:
    on_the_line = _figures(BASE * 0.5, 0.5)  # neither low nor recovered
    cycles = [_figures(0.5, None), _figures(0.5, None), *[on_the_line] * 6]
    assert not on_the_line.low
    assert not on_the_line.recovered
    assert _replay(monkeypatch, cycles) == [flow_rate.DROPPED]
