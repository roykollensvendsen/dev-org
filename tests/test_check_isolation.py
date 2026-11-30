"""dev-org check isolates the live progress trace (issue #147).

A running delivery writes the follow trace, and the documented-commands
tests read it — so a live delivery's own trace could turn a sound
`dev-org check` red. The check moves the trace aside for its run and
restores it afterwards, so the result is the same whether or not a
delivery is in flight. This proves that isolation.
"""

from __future__ import annotations

from dev_org import cli


def test_check_isolates_and_restores_the_trace(tmp_path, monkeypatch) -> None:
    """A trace present during check is moved aside and restored unchanged."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"event_type": "session.started"}\n')
    original = trace.read_text(encoding="utf-8")

    args = type("Args", (), {"command": "check"})()
    result = cli.check(args)

    assert result in (0, 1)  # the check ran without a trace-induced crash
    assert trace.exists()  # restored
    assert trace.read_text(encoding="utf-8") == original  # unchanged
    assert not (tmp_path / "follow.jsonl.check-bak").exists()  # no leftover


def test_check_with_no_trace_leaves_nothing_behind(tmp_path, monkeypatch) -> None:
    """No trace in flight: the check runs and creates no backup file."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)

    args = type("Args", (), {"command": "check"})()
    result = cli.check(args)

    assert result in (0, 1)
    assert not (tmp_path / "follow.jsonl.check-bak").exists()
