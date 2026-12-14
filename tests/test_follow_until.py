"""follow --json --until-state waits on an issue and exits on its outcome (t-GH-778).

A script that waits for an issue to merge used to poll again and again. This
pins the state-wait: ``follow --json --until-state <state>`` prints the issue's
events one per line and exits 0 when the issue reaches the state, or a fixed
non-zero code (1) when it ends in a different state first (criterion 1).

The ending is proven from a stored fixture (criterion 3): a frozen JSONL trace
that ends on a merge is read through the recovery-trace fallback, so the test
needs no durable store. The issue's ending events live in the temporary trace
and the durable log alike; the wait reads the same shape from either (P7).
"""

from __future__ import annotations

import json

import pytest

from dev_org import cli_shell, service
from dev_org.cli_shell import Exit


def _record(
    *,
    event_type: str,
    task_id: str,
    occurred_at: str,
    attempt: str | None = None,
    payload: dict | None = None,
) -> dict:
    """One stored event as the trace would hold it."""
    record: dict = {
        "event_type": event_type,
        "task_id": task_id,
        "occurred_at": occurred_at,
    }
    if attempt is not None:
        record["attempt_id"] = attempt
    if payload:
        record["payload"] = payload
    return record


def _trace_text(records: list[dict]) -> str:
    """The stored trace text: one JSON object per line."""
    return "".join(json.dumps(record) + "\n" for record in records)


def _merged_fixture() -> str:
    """One issue's stored stream ending on a merge (the criterion's fixture)."""
    return _trace_text(
        [
            _record(event_type="loop.picked", task_id="t-GH-13", occurred_at="2026-12-01T09:00:00Z"),
            _record(
                event_type="session.started",
                task_id="t-GH-13",
                attempt="a-13",
                occurred_at="2026-12-01T09:00:01Z",
                payload={"model": "engy/deepseek"},
            ),
            _record(
                event_type="task.progress",
                task_id="t-GH-13",
                attempt="a-13",
                occurred_at="2026-12-01T09:10:00Z",
                payload={"commit": "abc123", "commit_subject": "fix the price"},
            ),
            _record(
                event_type="pr.opened",
                task_id="t-GH-13",
                attempt="a-13",
                occurred_at="2026-12-01T09:20:00Z",
                payload={"pr": 21},
            ),
            _record(
                event_type="pr.merged",
                task_id="t-GH-13",
                attempt="a-13",
                occurred_at="2026-12-01T09:30:00Z",
                payload={"pr": 21},
            ),
            _record(
                event_type="issue.closed",
                task_id="t-GH-13",
                attempt="a-13",
                occurred_at="2026-12-01T09:30:01Z",
                payload={"board_state": "done"},
            ),
        ]
    )


def _failed_fixture() -> str:
    """The same shape, but the issue ends on a failure, not a merge."""
    return _trace_text(
        [
            _record(event_type="loop.picked", task_id="t-GH-14", occurred_at="2026-12-01T10:00:00Z"),
            _record(
                event_type="loop.failed",
                task_id="t-GH-14",
                attempt="a-14",
                occurred_at="2026-12-01T10:20:00Z",
                payload={"reason": "out of budget"},
            ),
        ]
    )


def _write_trace(tmp_path, text: str):
    """Write a stored fixture trace into an isolated config folder."""
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "follow.jsonl").write_text(text, encoding="utf-8")
    return cfg


def _wait(task: str, state_word: str, tmp_path, text: str) -> int:
    """Run the state-wait reading a stored fixture, and return the exit code."""
    monkey = pytest.MonkeyPatch()
    monkey.setattr(service, "CONFIG_DIR", _write_trace(tmp_path, text))
    try:
        return service._follow_until(task, state_word)  # noqa: SLF001 - the seam under test
    finally:
        monkey.undo()


def test_a_follow_that_ends_on_a_merge_exits_zero(tmp_path, capsys: pytest.CaptureFixture) -> None:
    """Criterion 3: a stored fixture ending on a merge gives exit 0 for ``merged``.

    The wait prints one event per line and reaches 0 when the issue's log shows
    the merge — the exact behaviour the supervising session polls for today.
    """
    code = _wait("t-GH-13", "merged", tmp_path, _merged_fixture())
    assert code == int(Exit.OK)
    lines = capsys.readouterr().out.splitlines()
    # One event record per line, in the stored order, ending on the merge.
    assert len(lines) == 6
    assert "loop.picked" in lines[0]
    assert "pr.merged" in lines[4]
    assert "issue.closed" in lines[5]
    # Every line is one JSON object of the event schema.
    for line in lines:
        assert json.loads(line)["schema_version"] == "dev-org.event.v1"


def test_a_follow_that_ends_in_another_state_exits_one(tmp_path) -> None:
    """A wait for ``merged`` that ends on a failure exits 1, not 0.

    The fixed non-zero code is within the closed six-code set (CLI-R6,
    ADR-DEV-031): a script reads it as "did not reach the goal".
    """
    code = _wait("t-GH-14", "merged", tmp_path, _failed_fixture())
    assert code == int(Exit.FAILED)


def test_a_follow_that_never_reaches_or_ends_exits_one(tmp_path) -> None:
    """An issue still in flight, with no terminal event, is not done yet.

    A script that asked to wait must not mistake "not there yet" for success;
    the non-zero code keeps it from acting on an unfinished issue.
    """
    only_started = _trace_text(
        [_record(event_type="loop.picked", task_id="t-GH-15", occurred_at="2026-12-01T11:00:00Z")]
    )
    code = _wait("t-GH-15", "merged", tmp_path, only_started)
    assert code == int(Exit.FAILED)


def test_an_unknown_state_word_is_a_usage_error() -> None:
    """A state word follow cannot wait for is refused before any read."""
    with pytest.raises(cli_shell.CliError) as refusal:
        service._follow_until("t-GH-13", "wontons")  # noqa: SLF001 - the seam under test
    assert refusal.value.exit == Exit.USAGE
    assert refusal.value.next == "dev-org follow --help"
