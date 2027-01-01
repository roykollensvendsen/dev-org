"""A view issue dev-org writes names the demo it follows (issue #3245)."""

from __future__ import annotations

from dev_org.model.slices.slice_faults import parse_body, parse_issue
from dev_org.model.slices.view_demo import NO_DEMO_WORDS

VIEW_ISSUE = """## Why

The Layers grid hides the sub-levels.

## Acceptance criteria

- [ ] Enter on the Layers grid opens a new page with the sub-levels.
- [ ] A test presses Enter and sees the page.
{demo}
## Expected files

- src/dev_org/entries/tui/layers.py
- tests/test_layers.py

## Depends on

- nothing
"""

DATA_ONLY = """## Why

The Sub-levels view counts a module twice when it has two owners.

## Acceptance criteria

- [ ] The Sub-levels view reads each module once.
- [ ] A test with a module of two owners shows it once.

## Expected files

- src/dev_org/entries/tui/sublevels_data.py
- tests/test_sublevels_data.py

## Depends on

- nothing
"""


def _codes(parsed) -> list[str]:
    return [fault.code for fault in parsed.faults]


def test_a_view_issue_that_names_no_demo_is_refused():
    parsed = parse_body(VIEW_ISSUE.format(demo=""))
    assert _codes(parsed) == ["no_demo"]
    assert parsed.faults[0].words == NO_DEMO_WORDS


def test_a_view_issue_that_names_its_demo_and_view_passes():
    body = VIEW_ISSUE.format(demo="\nDemo: docs/design/tui-demo/quality_draft.py - the Sub-levels view\n")
    assert parse_body(body).faults == ()


def test_a_view_issue_no_demo_shows_waits_for_a_human():
    body = VIEW_ISSUE.format(demo="\nDemo: none shows it.\n")
    held = parse_issue(body, labels=("type:delivery", "prio:2", "needs:human"))
    ready = parse_issue(body, labels=("type:delivery", "prio:2", "ready"))
    assert _codes(held) == []
    assert _codes(ready) == ["no_demo"]


def test_a_view_issue_that_only_changes_how_a_view_reads_data_needs_no_demo():
    assert parse_body(DATA_ONLY).faults == ()


def test_an_issue_outside_the_view_needs_no_demo():
    body = VIEW_ISSUE.format(demo="").replace(
        "src/dev_org/entries/tui/layers.py", "src/dev_org/core/layers.py"
    )
    assert parse_body(body).faults == ()
