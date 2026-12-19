"""Every ``git filter-branch`` call skips git's 10-second pause (issue #1959).

Unless ``FILTER_BRANCH_SQUELCH_WARNING`` is set, ``git filter-branch`` prints
a warning and then sleeps 10 seconds. dev-org runs it up to three times per
delivery and the delivery tests run it hundreds of times, so a call that
forgets the variable costs every delivery's checks minutes.
"""

from __future__ import annotations

import pathlib

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"


def _runs_filter_branch(text: str) -> bool:
    """Whether the source passes ``filter-branch`` as a command argument."""
    return '"filter-branch"' in text


def test_every_filter_branch_call_skips_the_pause() -> None:
    """AC2: a file that runs filter-branch also sets the variable that skips the pause."""
    callers = [path for path in SRC.rglob("*.py") if _runs_filter_branch(path.read_text(encoding="utf-8"))]
    assert callers, "no filter-branch call found; the scan itself is broken"
    missing = []
    for path in callers:
        text = path.read_text(encoding="utf-8")
        if "FILTER_BRANCH_SQUELCH_WARNING" not in text and "quiet_filter_branch_env()" not in text:
            missing.append(str(path.relative_to(SRC)))
    assert missing == []


def test_the_scan_sees_a_call_without_the_variable() -> None:
    """The guard is not vacuous: a bare call is reported."""
    bare = 'sp.run(["git", "filter-branch", "-f", "--msg-filter", "cat"])'
    assert _runs_filter_branch(bare)
    assert "FILTER_BRANCH_SQUELCH_WARNING" not in bare
