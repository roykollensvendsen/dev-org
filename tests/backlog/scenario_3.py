"""The fault injected: a delivery waits on a still-open dependency.

A slice whose ``## Depends on`` names an issue still on the open board must
not start ahead of its dependency. The loop must hold it, name the open
dependency as the reason, and route the work to the dependency instead (the
dependency inherits the dependent's priority, so the chain does not starve).
The night failure class this guards: an issue behind an open dependency was
either started too early or held silently with no reason named. This scenario
builds a prio:1 issue waiting on a prio:2 dependency, runs the loop, and
asserts the dependency is delivered while the dependent is skipped with the
reason naming the open dependency.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from tests.backlog.runner import Trail

from tests.backlog.runner import build_backlog

NAME = "a delivery held on an open dependency is skipped with the reason"


def dependent_body() -> str:
    """The waiting slice body: it declares the dependency on issue 5."""
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- #5\n"
    )


def dependency_body() -> str:
    """The dependency's own ready slice body."""
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/dep.py\n\n## Depends on\n\n- nothing\n"
    )


def issues() -> list[dict[str, object]]:
    """The constructed backlog: a dependent and its still-open dependency."""
    return [
        {
            "external_id": "3",
            "title": "waits on 5",
            "state": "Open",
            "labels": ["type:delivery", "prio:1", "ready"],
            "body": dependent_body(),
        },
        {
            "external_id": "5",
            "title": "the dependency",
            "state": "Open",
            "labels": ["type:delivery", "prio:2", "ready"],
            "body": dependency_body(),
        },
    ]


def build(board_dir: Path) -> None:
    """Write the dependent and its open dependency onto the board."""
    build_backlog(issues(), board_dir)


def assert_trail(trail: Trail) -> None:
    """Assert the dependency won and the dependent was held with the reason named."""
    assert trail.delivered() == ["5"], "the loop must deliver the open dependency, not the dependent"
    assert trail.picked() == ["5"]
    though = trail.skip_reason("3")
    assert though is not None
    assert "waits for #5 to merge" in though, f"the held issue's reason must name the dependency: {though}"
