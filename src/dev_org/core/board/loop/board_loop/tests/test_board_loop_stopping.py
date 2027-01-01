"""The board loop's stop requests, tested without a whole loop (issue #3073)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.stopping import StopRequests

if TYPE_CHECKING:
    from collections.abc import Callable

FOLDER = Path(__file__).resolve().parents[7] / "src" / "dev_org" / "core" / "board" / "loop" / "board_loop"
MOVED = ("request_stop", "requested_stop", "_refresh_remote_author", "_stopping", "_stop_source")


class _Stops(StopRequests):
    """The stop requests alone, with the fields the loop would have set."""

    def __init__(self, remote_stop: Callable[[], str | None]) -> None:
        self._stop_requested = False
        self._remote_stop = remote_stop
        self._remote_author = None

    def stopping(self) -> bool:
        return self._stopping()

    def source(self) -> str:
        return self._stop_source()


def _answers(*answers: str | None) -> Callable[[], str | None]:
    """A request from outside that gives these answers, one for each read."""
    remaining = iter(answers)
    return lambda: next(remaining)


def test_a_stop_asked_for_in_this_process_names_this_process() -> None:
    stops = _Stops(lambda: None)
    assert not stops.requested_stop
    stops.request_stop()
    assert stops.requested_stop
    assert stops.stopping()
    assert stops.source() == "this process"


def test_a_stop_from_outside_names_its_author() -> None:
    stops = _Stops(_answers(None, "dev-org stop"))
    assert not stops.stopping()  # nobody has asked yet, so the next read asks again
    assert stops.stopping()
    assert stops.source() == "dev-org stop"


def test_a_stop_from_outside_that_names_nobody_still_stops() -> None:
    stops = _Stops(lambda: "")
    assert stops.requested_stop
    assert stops.source() == "author unknown"


def test_the_first_author_read_is_kept() -> None:
    stops = _Stops(_answers("dev-org stop", "dev-org interrupt"))
    assert stops.requested_stop
    assert stops.source() == "dev-org stop"


def test_the_loop_takes_its_stop_handling_from_the_new_file() -> None:
    assert issubclass(BoardLoop, StopRequests)
    for name in MOVED:
        assert name in vars(StopRequests)
        assert getattr(BoardLoop, name) is getattr(StopRequests, name)
    lines = (FOLDER / "loop.py").read_text(encoding="utf-8").splitlines()
    assert len(lines) < 760
