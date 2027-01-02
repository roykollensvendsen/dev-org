"""Starting the loop again ends a pause for a refused key (DEL-R20, DEL-R9, issue #5693).

Before this change the pause lived only in the running loop's memory, so
``dev-org start`` said the loop was already running and the loop stayed
still. These tests prove that start lifts the pause the loop stored, that
the loop picks again and says who resumed it, that a reset time still to
come is left to end the pause by itself, and that a file from a loop that
has ended holds nothing.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.failures.provider_refusal import ProviderRefusedError, provider_refusal
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_control import checks_pause, refusal_pause
from dev_org.service.loop.loop_control.checks_pause import ChecksPauseFile
from dev_org.service.loop.loop_control.refusal_pause import RefusalPauseFile

if TYPE_CHECKING:
    import pathlib

    import pytest

NO_KEY = "Error code: 401 - invalid x-api-key"
LIMIT = "You've hit your limit, resets at 2026-12-28T15:00:00Z"

type Events = list[tuple[str, dict[str, object]]]


def _issue(number: int) -> BoardIssue:
    return BoardIssue(external_id=str(number), title=f"Issue {number}", body="", labels=frozenset({"ready"}))


def _loop(words: str, events: Events, pause: RefusalPauseFile, delivered: list[str]) -> BoardLoop:
    """A loop whose every delivery the provider refuses, with its pause kept in ``pause``."""
    refused = provider_refusal(words, datetime.now(UTC) - timedelta(hours=1))
    assert refused is not None

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        raise ProviderRefusedError(refused)

    loop = BoardLoop(
        fetch=lambda: [_issue(1), _issue(2)],
        deliver=deliver,
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.provider_pause.store, loop.provider_pause.lifted = pause.store, pause.lifted
    return loop


def _start(monkeypatch: pytest.MonkeyPatch, pause: RefusalPauseFile) -> int:
    """Run ``dev-org start`` on the folder of ``pause``, with the hub and checks taken as fine.

    Start reads the file through its own object, as its own process does.
    """
    monkeypatch.setattr(refusal_pause, "RefusalPauseFile", lambda: RefusalPauseFile(pause.path.parent))
    monkeypatch.setattr(loop_control, "_refused_start", lambda _state: False)
    monkeypatch.setattr(checks_pause, "ChecksPauseFile", lambda: ChecksPauseFile(state_dir=pause.path.parent))
    return loop_control.start_loop(argparse.Namespace())


def _kinds(events: Events, kind: str) -> list[dict[str, object]]:
    return [payload for k, payload in events if k == kind]


def test_start_lifts_a_refusal_and_the_loop_picks_again(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Start removes the stored pause and exits 0; the loop resumes by dev-org start and picks."""
    events: Events = []
    delivered: list[str] = []
    pause = RefusalPauseFile(tmp_path)
    loop = _loop(NO_KEY, events, pause, delivered)
    loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    assert delivered == ["1"]
    assert pause.path.exists()

    assert _start(monkeypatch, pause) == 0
    assert "pause for the provider's refusal is lifted" in capsys.readouterr().out
    assert not pause.path.exists()

    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert [p["by"] for p in _kinds(events, "loop.resumed")] == ["dev-org start"]
    assert len(delivered) == 2  # the loop picked again


def test_start_before_the_reset_time_says_when_and_exits_1(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A reset time still to come keeps the pause: start changes nothing, says when, and exits 1."""
    pause = RefusalPauseFile(tmp_path)
    resumes = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    pause.store({"reason": "limit_reached", "error": LIMIT, "resumes": resumes})
    before = pause.path.read_text(encoding="utf-8")

    assert _start(monkeypatch, pause) == 1

    assert f"resets at {resumes}" in capsys.readouterr().out
    assert pause.path.read_text(encoding="utf-8") == before
    assert not pause.lifted()


def test_a_second_refusal_pauses_again_and_an_old_file_holds_nothing(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a start, a new refusal writes a new loop.paused; a dead loop's file is only removed."""
    events: Events = []
    delivered: list[str] = []
    pause = RefusalPauseFile(tmp_path)
    loop = _loop(NO_KEY, events, pause, delivered)
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert _start(monkeypatch, pause) == 0
    loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    assert len(_kinds(events, "loop.paused")) == 2
    assert pause.path.exists()

    RefusalPauseFile(tmp_path / "old").store({"reason": "no_access", "error": NO_KEY, "resumes": None})
    fresh_delivered: list[str] = []
    fresh = _loop(NO_KEY, [], RefusalPauseFile(tmp_path / "old"), fresh_delivered)
    fresh.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert fresh_delivered == ["1"]  # the old file held nothing: the new loop picked

    ended = RefusalPauseFile(tmp_path / "ended")
    ended.store({"reason": "no_access", "error": NO_KEY, "resumes": None})
    assert refusal_pause.answer_start(ended, alive=lambda _pid: False) is None
    assert not ended.path.exists()
