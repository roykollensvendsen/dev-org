"""``devorg_needs_me`` counts the needs and their kinds, then names them oldest first (VOICE-R15, issue #6454).

The voice tool reads a copy of the reference story's records folder with
three needs and a paused loop. The times of the needs are written in
different offsets, so only their moments, not their text, give the right
order. The last test holds the voice order equal to NEEDS YOU in
``dev-org status`` for the reference story.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
from typing import TYPE_CHECKING, Any

from tests.test_cli_status import _needs_block, _run_status, story_env

from dev_org.entries.voice.look.service import LookService
from dev_org.entries.voice.say import build_say

if TYPE_CHECKING:
    import pytest

__all__ = ["story_env"]

#: The reference story's records folder.
SHOP = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"

#: Each need written into the copy: issue, kind, and when it began. Issue 15
#: began at 07:50 UTC, written at an offset of minus one hour, so as text it
#: would sort before issue 17's 07:00.
NEEDS: dict[int, tuple[str, str]] = {
    15: ("question", "2026-12-02T06:50:00-01:00"),
    16: ("split", "2026-12-01T15:40:24Z"),
    17: ("approval", "2026-12-02T07:00:00Z"),
}

#: The order VOICE-R15 asks for: oldest first.
OLDEST_FIRST = [16, 17, 15]

_ISSUE_LINE = re.compile(r"^\S+ #(\d+) ")


def _records(tmp_path: pathlib.Path, *, paused: bool) -> pathlib.Path:
    """A copy of the story with three needs, and the loop paused when asked."""
    folder = tmp_path / "shop"
    shutil.copytree(SHOP, folder)
    board = json.loads((folder / "board.json").read_text())
    for issue in board["issues"]:
        if issue["issue"] in NEEDS:
            kind, since = NEEDS[issue["issue"]]
            issue["state"] = "needs you"
            issue["needs"] = {**(issue.get("needs") or {}), "kind": kind, "since": since, "asks": "Which way"}
    (folder / "board.json").write_text(json.dumps(board))
    if paused:
        loop = json.loads((folder / "loop.json").read_text())
        loop.update(state="paused", needs_operator=True, needs_asks="the provider refused the key")
        (folder / "loop.json").write_text(json.dumps(loop))
    return folder


def _answer(tmp_path: pathlib.Path, *, paused: bool) -> dict[str, Any]:
    """The ``devorg_needs_me`` answer over the copied records."""
    service = LookService(fixture_dir=_records(tmp_path, paused=paused), state_dir=tmp_path / "state")
    return service.call("devorg_needs_me", {})


def _named_at(say: str, number: int) -> int:
    """Where the spoken answer first names one issue."""
    return say.lower().find(f"issue {number}")


def test_the_first_sentence_gives_the_count_and_the_kinds(tmp_path: pathlib.Path) -> None:
    say = build_say(_answer(tmp_path, paused=True))
    first = say.split(". ")[0]
    assert first == "4 things need you: 1 split, 1 approval, 1 question and 1 stopped thing", say
    named = [_named_at(say, number) for number in NEEDS if _named_at(say, number) >= 0]
    assert named, say
    assert min(named) > len(first), say


def test_the_items_follow_oldest_first_by_their_moment(tmp_path: pathlib.Path) -> None:
    answer = _answer(tmp_path, paused=False)
    assert [item["issue"] for item in answer["data"]["items"]] == OLDEST_FIRST
    say = build_say(answer)
    places = [_named_at(say, number) for number in OLDEST_FIRST]
    assert min(places) >= 0, say
    assert places == sorted(places), say


def test_a_paused_loop_is_named_after_every_other_item(tmp_path: pathlib.Path) -> None:
    answer = _answer(tmp_path, paused=True)
    items = answer["data"]["items"]
    assert [item["issue"] for item in items] == [*OLDEST_FIRST, None]
    say = build_say(answer)
    loop_at = say.find("The loop is stopped: the provider refused the key.")
    rest_at = say.find("And 1 more need you.")
    assert rest_at > max(_named_at(say, number) for number in NEEDS), say
    assert loop_at > rest_at, f"the paused loop is not named last: {say}"


def test_the_voice_order_is_the_order_of_needs_you_in_status(
    capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    block = _needs_block(_run_status(capsys))
    shown = [int(found.group(1)) for found in map(_ISSUE_LINE.match, block) if found]
    answer = LookService(fixture_dir=SHOP, state_dir=tmp_path).call("devorg_needs_me", {})
    spoken = [item["issue"] for item in answer["data"]["items"]]
    assert len(shown) > 1, block
    assert spoken == shown, f"dev-org status lists {shown}, the voice {spoken}"
