"""The status tool answers within 4 seconds, whatever one source does (VOICE-R29).

A source read is given up 1 second before the tool's limit, so a board
or a log that hangs counts as lost: its fields are null, ``reason``
names it, and the ``say`` says it could not be read (VOICE-R13). The
hanging source is a stub that waits on an event, so no hub, engine or
GitHub is started; the event is set at the end, so no thread lingers.
"""

from __future__ import annotations

import pathlib
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.look.limits import TOOL_LIMITS, read_within, source_limit
from dev_org.entries.voice.plugin import VoicePlugin

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

FIXTURE = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"


@pytest.fixture
def release() -> Iterator[threading.Event]:
    """The event a hanging source waits on, set when the test ends."""
    event = threading.Event()
    yield event
    event.set()


def _hang(monkeypatch: pytest.MonkeyPatch, release: threading.Event, file_name: str) -> None:
    """Make one record file a source that never answers until released."""
    real_read = pathlib.Path.read_text

    def read_text(path: pathlib.Path, *args: Any, **kwargs: Any) -> str:
        if path.name == file_name:
            release.wait()
        return real_read(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_text", read_text)


def _timed_status() -> tuple[dict[str, Any], float]:
    """One status answer from the reference records, and the seconds it took."""
    plugin = VoicePlugin(LookService(fixture_dir=FIXTURE))
    started = time.monotonic()
    answer = plugin.status()
    return answer, time.monotonic() - started


def test_status_names_a_board_that_never_answers_as_unknown_within_four_seconds(
    monkeypatch: pytest.MonkeyPatch, release: threading.Event
) -> None:
    """A hung board: the answer comes in time, the board is lost and said so."""
    _hang(monkeypatch, release, "board.json")
    answer, seconds = _timed_status()
    assert seconds < TOOL_LIMITS["devorg_status"]
    assert answer["outcome"] == "unreachable"
    assert answer["reason"] == "board"
    assert answer["sources"]["board"] == "unreachable"
    assert "I cannot read the board: it did not answer in time." in answer["say"]
    assert all(issue["title"] is None for issue in answer["data"]["running"]["issues"])


def test_status_gives_up_on_a_hung_log_at_three_seconds(
    monkeypatch: pytest.MonkeyPatch, release: threading.Event
) -> None:
    """A hung log is given up at 3 seconds, not before and not much after."""
    _hang(monkeypatch, release, "log.json")
    answer, seconds = _timed_status()
    assert source_limit("devorg_status") == pytest.approx(3.0)
    assert 3.0 <= seconds < 3.5
    assert answer["reason"] == "log"
    assert answer["say"].startswith("I cannot read dev-org's log: it did not answer in time.")


def test_reads_share_one_deadline_and_a_quick_one_still_answers() -> None:
    """Two slow reads cost the limit once; a read that answers in time is kept."""
    gate = threading.Event()
    reads: dict[str, Callable[[], Any]] = {"slow": gate.wait, "also_slow": gate.wait, "quick": lambda: "here"}
    started = time.monotonic()
    values, late = read_within(reads, 0.3)
    seconds = time.monotonic() - started
    gate.set()
    assert values == {"quick": "here"}
    assert late == {"slow", "also_slow"}
    assert seconds < 0.5


def test_a_tool_without_a_limit_reads_its_sources_as_before() -> None:
    """Only the look tools have a limit so far; a steer tool waits as before."""
    assert source_limit("devorg_loop") is None
