"""A Quality tab chart names the time and commit of the newest record it draws (issue #3748)."""

from __future__ import annotations

from dev_org.entries.tui import quality_head
from dev_org.entries.tui.quality import coupling_trend, trend


def test_a_trend_chart_title_names_the_newest_history_record() -> None:
    doc = {
        "commit": "aaaaaaaaaaaa",
        "measured_at": "2026-12-24T10:00:00+00:00",
        "history": [
            {"commit": "11111111ffff", "measured_at": "2026-12-20T10:00:00+00:00"},
            {"commit": "876eb3f9ffff", "measured_at": "2026-12-21T10:00:00+00:00"},
        ],
    }
    for view in (trend.VIEW, coupling_trend.VIEW):
        line = quality_head.head(doc, view, "title").plain
        assert "charted to 21.12 11.00 at 876eb3f9" in line
    assert "measured 24.12 11.00 at aaaaaaaa" in quality_head.head(doc, "Summary").plain


def test_a_chart_without_history_says_so() -> None:
    doc = {"commit": "aaaaaaaa", "measured_at": "2026-12-24T10:00:00+00:00"}
    assert "no history recorded" in quality_head.head(doc, trend.VIEW, "title").plain
