"""Every event that ends a ready pull request is one dev-org really records (issue #3677).

The flow diagnosis stops counting a pull request as ready at the first of
``GONE_EVENTS``. If a step renamed the event it writes when it closes a pull
request, the guard would silently stop seeing the close, and a fresh pick
like issue #3307's at 07.53 UTC on 24 December would be named a re-pick again.
"""

from __future__ import annotations

from pathlib import Path

from dev_org.core.merge.drafts.ready_pr_guard import DRAFTED_EVENT, GONE_EVENTS

_SOURCE = Path(__file__).resolve().parents[1] / "src" / "dev_org"
_GUARD = _SOURCE / "core" / "merge" / "drafts" / "ready_pr_guard.py"


def _written_elsewhere(event: str) -> bool:
    """Whether a module other than the guard itself names ``event`` as a literal."""
    quoted = f'"{event}"'
    return any(quoted in path.read_text(encoding="utf-8") for path in _SOURCE.rglob("*.py") if path != _GUARD)


def test_each_event_that_ends_a_ready_pr_is_written_by_some_step() -> None:
    """A closing event the guard waits for but no step writes would never release an issue."""
    assert {"pr.merged", "ci.handback_dropped"} <= GONE_EVENTS
    assert [event for event in sorted(GONE_EVENTS) if not _written_elsewhere(event)] == []


def test_the_drafting_that_ends_a_ready_pr_is_written_by_the_red_pr_sweep() -> None:
    """Issue #4391: a renamed drafting event would make each pick that mends a red draft a re-pick."""
    assert _written_elsewhere(DRAFTED_EVENT)
