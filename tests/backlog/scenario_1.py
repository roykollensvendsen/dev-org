"""The fault injected: a non-``ready`` prio:1 issue versus a ready one.

The 2026-12-05 night: a stale checkout's selection picked a non-ready
prio:1 issue and started an engine session for it. The loop must never start
a slice the operator has not marked ``ready`` (BOARD-R14), however high its
priority, while a ready issue is waiting. This scenario builds a prio:1
issue with no ``ready`` label next to a prio:2 ready issue, runs the loop,
and asserts the ready one is picked and delivered while the non-ready one is
skipped with the ready label named. A selection that picked the unready
issue (the night's fault) would fail this scenario.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from tests.backlog.runner import Trail

from tests.backlog.runner import build_backlog

NAME = "non-ready prio:1 stays behind a ready issue"

#: A slice body that follows the grammar, ready to be labelled ``ready``.
SLICE_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


def issues() -> list[dict[str, object]]:
    """The constructed backlog: an unready high-band issue and a ready one."""
    return [
        {
            "external_id": "1",
            "title": "high, not ready",
            "state": "Open",
            "labels": ["type:delivery", "prio:1"],
            "body": SLICE_BODY,
        },
        {
            "external_id": "2",
            "title": "ready delivery",
            "state": "Open",
            "labels": ["type:delivery", "prio:2", "ready"],
            "body": SLICE_BODY,
        },
    ]


def build(board_dir: Path) -> None:
    """Write the pair of issues onto the board so the loop can read them."""
    build_backlog(issues(), board_dir)


def assert_trail(trail: Trail) -> None:
    """Assert the ready issue was delivered and the unready one skipped as such."""
    assert trail.picked() == ["2"], "the ready prio:2 issue must win over the unready prio:1"
    assert trail.delivered() == ["2"]
    # The high-band unready issue is skipped with the ready label named, so
    # the operator sees why it waits instead of the loop silently starting it.
    assert trail.skip_reason("1") == "it is not labelled ready"
