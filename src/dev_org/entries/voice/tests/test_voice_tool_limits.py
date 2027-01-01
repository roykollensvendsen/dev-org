"""Every look tool but status answers within 10 seconds, whatever one source does (VOICE-R29).

A source read is given up 1 second before the tool's limit, so a board
or a log that never answers counts as lost, and the ``say`` names it as
unknown, never as 0 or empty (VOICE-R13). The hanging source is a stub
that waits on an event, and the reads wait on a fake clock that moves
the full wait at once, so the test does not sit through 9 real seconds.
"""

from __future__ import annotations

import pathlib
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.entries.voice.look import LookService, limits
from dev_org.entries.voice.plugin import VoicePlugin

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

FIXTURE = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"

#: Each look tool but status, and how the test asks it.
LOOK_CALLS: dict[str, Callable[[VoicePlugin], dict[str, Any]]] = {
    "devorg_whats_new": VoicePlugin.whats_new,
    "devorg_needs_me": VoicePlugin.needs_me,
    "devorg_delivery": lambda plugin: plugin.delivery(12),
    "devorg_next": VoicePlugin.next_issue,
    "devorg_recap": VoicePlugin.recap,
}

#: How each record file is named when it is lost, in the words of the say.
SPOKEN = {"board.json": "the board", "log.json": "dev-org's log"}

#: The real seconds a hung read is given before the fake clock moves on.
_GRACE = 0.05


class FakeClock(limits.Clock):
    """A clock that moves the whole wait at once when a read does not end."""

    def __init__(self) -> None:
        """Start at zero, with nothing waited yet."""
        self.seconds = 0.0

    def now(self) -> float:
        """The fake seconds waited so far."""
        return self.seconds

    def wait(self, thread: threading.Thread, seconds: float) -> None:
        """Let a quick read end in real time; a hung one costs the full wait."""
        thread.join(_GRACE)
        if thread.is_alive():
            self.seconds += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """The fake clock every read waits on during the test."""
    fake = FakeClock()
    monkeypatch.setattr(limits, "CLOCK", fake)
    return fake


@pytest.fixture
def hang(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], None]]:
    """Make one record file a source that never answers, released when the test ends."""
    release = threading.Event()
    real_read = pathlib.Path.read_text

    def hang_file(file_name: str) -> None:
        def read_text(path: pathlib.Path, *args: Any, **kwargs: Any) -> str:
            if path.name == file_name:
                release.wait()
            return real_read(path, *args, **kwargs)

        monkeypatch.setattr(pathlib.Path, "read_text", read_text)

    yield hang_file
    release.set()


#: Every look tool but status, with each record file that may hang.
CASES = [(tool, file_name) for tool in sorted(LOOK_CALLS) for file_name in sorted(SPOKEN)]


def _timed(tool: str, clock: FakeClock, tmp_path: pathlib.Path) -> tuple[dict[str, Any], float]:
    """One answer of the tool, and its seconds: the fake wait plus the real work."""
    plugin = VoicePlugin(LookService(fixture_dir=FIXTURE, state_dir=tmp_path))
    started = time.monotonic()
    answer = LOOK_CALLS[tool](plugin)
    return answer, clock.seconds + (time.monotonic() - started)


@pytest.mark.parametrize(("tool", "file_name"), CASES)
def test_every_look_tool_answers_within_ten_seconds(
    tool: str, file_name: str, clock: FakeClock, hang: Callable[[str], None], tmp_path: pathlib.Path
) -> None:
    """A source that never answers: the tool still answers inside its 10 seconds."""
    hang(file_name)
    answer, seconds = _timed(tool, clock, tmp_path)
    assert limits.TOOL_LIMITS[tool] == pytest.approx(10.0)
    assert seconds < limits.TOOL_LIMITS[tool]
    assert answer["outcome"] == "unreachable"


#: The real seconds all five tools may take together, so the file stays under 5 seconds.
_REAL_BUDGET = 2.0


def test_every_look_tool_waits_on_the_fake_clock_not_the_real_one(
    clock: FakeClock, hang: Callable[[str], None], tmp_path: pathlib.Path
) -> None:
    """With the board hung, all five tools together cost 45 fake seconds but little real time."""
    hang("board.json")
    started = time.monotonic()
    for tool in sorted(LOOK_CALLS):
        LOOK_CALLS[tool](VoicePlugin(LookService(fixture_dir=FIXTURE, state_dir=tmp_path / tool)))
    real_seconds = time.monotonic() - started
    assert clock.seconds == pytest.approx(9.0 * len(LOOK_CALLS))
    assert real_seconds < _REAL_BUDGET


#: Words that would claim a lost source holds nothing (VOICE-R13).
_EMPTY_WORDS = ("zero", " 0 ", "nothing", "no issue", "none", "does not exist")


@pytest.mark.parametrize(("tool", "file_name"), CASES)
def test_every_look_tool_gives_up_at_nine_seconds_and_names_the_source_unknown(
    tool: str, file_name: str, clock: FakeClock, hang: Callable[[str], None], tmp_path: pathlib.Path
) -> None:
    """The silent source is given up after at most 9 seconds, and said to be unknown."""
    hang(file_name)
    answer, _seconds = _timed(tool, clock, tmp_path)
    say = answer["say"]
    assert limits.source_limit(tool) == pytest.approx(9.0)
    assert clock.seconds <= 9.0
    assert answer["reason"] == file_name.removesuffix(".json")
    assert answer["sources"][answer["reason"]] == "unreachable"
    assert say.startswith(f"I cannot read {SPOKEN[file_name]}: it did not answer in time.")
    assert "I do not know" in say
    assert not [word for word in _EMPTY_WORDS if word in f" {say.lower()} "]
