"""The constructed-backlog scenario runner (issue #444).

A scenario is a constructed backlog — a directory of issue files carrying
labels, bodies, expected files and priorities — with one known fault
injected, and the whole loop run against it through the file-based board
adapter (``LocalBoard`` / ``--repo local:<dir>``). The runner drives one
pass and returns the full event trail, so a scenario can assert what the
loop picked, what it skipped and why, and what it delivered.

Convention: every failure class adds exactly one scenario. When a delivery
lands that fixes a class the night taught us (a green draft PR left a
draft; an issue re-picked after its merge; a stale checkout refused to
start; an engine key read from settings), that delivery adds exactly one
scenario file under ``tests/backlog/`` and one test in
``tests/test_backlog_suite.py``, and the scenario's docstring names the
failure class it injects. That is how the loop's whole workflow is re-tested
end to end as things change, instead of relying on unit gates alone.
"""

from __future__ import annotations

from tests.backlog.backlog import Recorded, build_backlog, run_once


def run_scenario(tmp_path, issues: list[dict[str, object]]) -> Recorded:
    """Build a constructed backlog and run the whole loop once over it.

    Returns the recorded event trail — the ``loop.picked``,
    ``loop.skipped`` (with reasons) and ``loop.delivered`` events — so the
    scenario asserts both what the loop started and what it held and why.
    ``tmp_path`` is a pytest per-test directory; the backlog is built inside
    it and the loop reads it through the local board adapter.
    """
    directory = tmp_path / "backlog"
    build_backlog(directory, issues)
    recorded = Recorded()
    run_once(directory, recorded)
    return recorded


__all__ = ["Recorded", "run_scenario"]
