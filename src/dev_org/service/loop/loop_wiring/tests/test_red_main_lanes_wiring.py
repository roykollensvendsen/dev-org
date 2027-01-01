"""The running loop gives its main watch the lane count and the waiting pull requests (issue #4492).

The bounds of the red-main lanes only work in the real loop when the loop's
guarded board read hands them the loop's own lanes and the open pull requests.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from dev_org.entries.commands import work
from dev_org.model.results.red_runs import waits_for_main_lines
from dev_org.service.loop.loop_wiring import handback, main_mend, merge_gateway

if TYPE_CHECKING:
    import pytest

    from dev_org.core.merge.main_watch.red_main_bound import LaneRoom

NOTE = "\n".join(waits_for_main_lines({"red_on_main": ["tests/test_a.py::test_b"]}))


class Adapter:
    """A host with two open pull requests, one of which waits for main."""

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"body": NOTE}, {"body": "Nothing about main"}]


class Watch:
    """Stands in for the main watch and keeps the lane room it was given."""

    rooms: ClassVar[list[LaneRoom]] = []

    def __init__(self, gateway: object, on_event: object, **kwargs: object) -> None:
        del gateway, on_event
        Watch.rooms.append(kwargs["room"])  # type: ignore[arg-type]

    def guard(self, fetch: object) -> object:
        return fetch


def test_the_running_loop_hands_its_lanes_and_waiting_prs_to_the_main_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(merge_gateway, "board_adapter", lambda _repo: Adapter())
    monkeypatch.setattr(main_mend, "main_mend", lambda _adapter: None)
    monkeypatch.setattr(handback, "red_draft_hold", lambda fetch, *_rest: fetch)
    monkeypatch.setattr(work, "MainWatchStep", Watch)
    Watch.rooms = []
    guarded_fetch = vars(work)["_guarded_fetch"]
    guarded_fetch("owner/repo", list, lambda _name, _payload: None, 3)
    (room,) = Watch.rooms
    assert room.lanes == 3
    assert room.waiting() == 1
