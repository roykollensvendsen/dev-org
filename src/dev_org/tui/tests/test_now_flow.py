"""The Now tab's started-issue rows and the flow Enter opens (issue #1824)."""

from __future__ import annotations

from dev_org.core.issue_flow import Back, IssueFlow
from dev_org.tui import now_flow
from dev_org.tui.world import RED


def _flow(tries: int) -> IssueFlow:
    return IssueFlow(
        1668,
        "working",
        "2026-12-19T10:00:00+00:00",
        visits={"queued": tries + 1, "working": tries},
        backs=[Back("working", "queued", "out of time", tries - 1)],
    )


def test_a_row_tried_three_times_is_red_and_the_title_takes_the_spare_width() -> None:
    _, narrow = now_flow.rows("dev-org", [_flow(3)], {1668: "Stuck"}, 80)
    cols, _ = now_flow.rows("dev-org", [_flow(2)], {1668: "Fine"}, 120)
    title, marks, tries = narrow[0][1]
    assert any(RED in str(span.style) for span in title.spans)
    assert RED in str(tries.style)
    assert marks.plain == "● ◉ ○ ○ ○"
    assert cols[0][1] == now_flow.title_width(120) > now_flow.title_width(80)


def test_the_flow_shows_each_step_and_every_way_back_with_its_reason() -> None:
    text = now_flow.flow_text(_flow(9), "Stuck").plain
    assert "working     x9" in text
    assert "working → queued  x8  out of time" in text
