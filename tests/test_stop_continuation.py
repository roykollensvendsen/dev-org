"""``dev-org stop <issue>`` ends a hand-back continuation too (issue #1377).

On 17 December a red-CI hand-back continued the open PR of issue #1347, and
``dev-org stop 1347`` answered that no attempt was running. These tests write
the continuation to the log the way the loop does and check the stop finds it.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.merge.ci.ci_handback import Continuation, running_continuation
from dev_org.entries.commands import status
from dev_org.entries.commands.stop import stop_issue

if TYPE_CHECKING:
    import pathlib

    import pytest


#: The attempt number the loop's continuation carries in these tests.
CONTINUED_ATTEMPT = 2


def _attempts(state: pathlib.Path) -> dict[str, dict[str, object]]:
    """The state folder's record of attempts, read as the stop wrote it."""
    path = state / "attempts.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _state(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """Point dev-org at a fresh state folder and log, and return the state folder."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.delenv("DEVORG_BOARD_DIR", raising=False)
    # The closing count of what needs you (CLI-R25) never reads the real board here.
    monkeypatch.setattr(status, "issue_now", lambda _n: status.IssueNow(lines=[], needs_you=0))
    return tmp_path / "state" / "dev-org"


def _log(tmp_path: pathlib.Path, *events: tuple[str, str]) -> None:
    """Write the issue #1347 events, oldest first, as the loop's log holds them."""
    place = tmp_path / "log"
    place.mkdir(parents=True, exist_ok=True)
    lines = []
    for seq, (event_type, at) in enumerate(events, start=1):
        record = {
            "schema": "dev-org.event.v1",
            "seq": seq,
            "event_id": f"e{seq}",
            "event_type": event_type,
            "occurred_at": at,
            "project": "example/shop",
            "issue": 1347,
            "attempt": CONTINUED_ATTEMPT,
            "source": "dev-org",
            "payload": {"issue": "1347", "pr": "1360"},
        }
        lines.append(json.dumps(record))
    (place / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_stop_ends_a_running_continuation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A continuation after the last finish is stopped like a first attempt (AC1, AC3)."""
    state = _state(monkeypatch, tmp_path)
    _log(
        tmp_path,
        ("delivery.finished", "2026-12-17T12:10:00Z"),
        ("delivery.continued", "2026-12-17T12:23:00Z"),
    )
    assert cli.main(["stop", "1347"]) == 0
    captured = capsys.readouterr()
    assert "has no attempt running" not in captured.err
    assert "the work stays on its branch" in captured.out
    assert "dev-org deliver 1347" in captured.out
    attempts = _attempts(state)
    assert attempts["1347"]["phase"] == "stopped"
    assert attempts["1347"]["attempt"] == CONTINUED_ATTEMPT


def test_deliver_queues_a_stopped_continuation_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The stopped continuation keeps its branch and deliver takes the hold off (AC2)."""
    state = _state(monkeypatch, tmp_path)
    _log(tmp_path, ("delivery.continued", "2026-12-17T12:23:00Z"))
    assert cli.main(["stop", "1347"]) == 0
    stop_issue.deliver_restart_stopped(1347)  # the deliver restart, direct
    assert "1347" not in _attempts(state)
    # The stop wrote its finish, so a second stop finds nothing running.
    assert cli.main(["stop", "1347"]) == 1


def test_a_finished_continuation_is_not_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A continuation that has finished leaves the refusal as it was."""
    _state(monkeypatch, tmp_path)
    _log(
        tmp_path,
        ("delivery.continued", "2026-12-17T12:23:00Z"),
        ("delivery.finished", "2026-12-17T12:40:00Z"),
    )
    assert cli.main(["stop", "1347"]) == 1
    assert "#1347 has no attempt running" in capsys.readouterr().err


def test_running_continuation_reads_the_last_start_after_the_last_finish() -> None:
    """The decision: a continuation or CI hand-back after the last finish is running."""
    assert running_continuation([]) is None
    assert running_continuation([("ci.handback", 3, "t1")]) == Continuation(attempt=3, started_at="t1")
    assert running_continuation([("ci.handback", None, "t1"), ("delivery.finished", 1, "t2")]) is None
