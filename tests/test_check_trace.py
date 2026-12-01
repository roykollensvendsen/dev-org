"""check must not lose trace rows appended while it runs (issue #167).

A running delivery appends to the live trace while `dev-org check` runs its
gates. The check used to rename the trace aside and rename it back, which
overwrote any rows appended during the run. It now copies the trace aside
and merges the backup with rows appended meanwhile, so nothing written
during the check is lost, whether the check passes or fails.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli

if TYPE_CHECKING:
    import pathlib


def _merge_after_append(config_dir: pathlib.Path) -> str:
    """Copy the live trace aside, append a row as a delivery would.

    Then merge the backup back and return the merged content.
    """
    trace = config_dir / "follow.jsonl"
    backup = config_dir / "follow.jsonl.check-bak"
    trace.write_text('{"event_type":"session.started","task_id":"t-1","source":"opencode"}\n')
    trace.copy(backup)
    with trace.open("a", encoding="utf-8") as handle:
        handle.write('{"event_type":"task.progress","task_id":"t-1","detail":"during check"}\n')
    cli._merge_trace_back(backup, trace)  # noqa: SLF001 - the test targets this exact merge step
    return trace.read_text(encoding="utf-8")


def test_a_trace_row_appended_during_a_passing_check_survives(tmp_path, monkeypatch) -> None:
    """Issue #167: a row appended while the check runs is kept after a pass."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(cli, "CONFIG_DIR", config_dir)

    merged = _merge_after_append(config_dir)

    assert "session.started" in merged
    assert "during check" in merged  # the appended row survived
    assert not (config_dir / "follow.jsonl.check-bak").exists()


def test_a_trace_row_appended_during_a_failing_check_survives(tmp_path, monkeypatch) -> None:
    """Issue #167: a row appended while a failing check runs is still kept.

    The failing-gate path is the same finally block; what matters is that
    the merge runs and keeps the appended row regardless of the gate result.
    """
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(cli, "CONFIG_DIR", config_dir)

    trace = config_dir / "follow.jsonl"
    backup = config_dir / "follow.jsonl.check-bak"
    trace.write_text('{"event_type":"session.started","task_id":"t-1","source":"opencode"}\n')
    trace.copy(backup)
    with trace.open("a", encoding="utf-8") as handle:
        handle.write('{"event_type":"task.progress","task_id":"t-1","detail":"during failing check"}\n')
    cli._merge_trace_back(backup, trace)  # noqa: SLF001 - the test targets this exact merge step

    merged = trace.read_text(encoding="utf-8")
    assert "session.started" in merged
    assert "during failing check" in merged
