"""The constructed-backlog suite (issue #444): every scenario runs.

Each scenario injects one failure class from the 2026-12-05 night and
runs the whole loop over a constructed backlog; a new failure class adds
exactly one scenario file under ``tests/backlog/`` and one test here.
"""

from __future__ import annotations

from tests.backlog import scenario_non_ready, scenario_torn_trace


def test_scenario_a_non_ready_issue_is_never_started(tmp_path) -> None:
    """A prio:1 issue without ready is skipped; the ready one is started."""
    scenario_non_ready.run(tmp_path)


def test_scenario_a_torn_trace_tail_does_not_stop_the_loop(tmp_path, monkeypatch) -> None:
    """The loop journals past a torn line, and the reader skips it."""
    scenario_torn_trace.run(tmp_path, monkeypatch)
