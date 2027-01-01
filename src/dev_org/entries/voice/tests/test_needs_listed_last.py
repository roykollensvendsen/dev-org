"""Every surface counts what needs the operator first and lists it last (BOX-R4, issue #5902).

Each surface has tests of its own; these check the rule across them, from
one story with two needs: #16 waits for a split, #15 for an answer. The
command line reads the story's board, the voice tool reads its records
folder, and each tmux delivery window reads the log of one of the two. A
failing check names the surface that broke the order.
"""

from __future__ import annotations

import pathlib
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tests.test_cli_status import _needs_block, _run_status, story_env

from dev_org.core.observe.log.log import make_record
from dev_org.core.observe.views.views import windows
from dev_org.entries.voice.look.service import LookService
from dev_org.entries.voice.say import build_say

if TYPE_CHECKING:
    import pytest

    from dev_org.core.observe.log.log import LogRecord

__all__ = ["story_env"]

#: The moment the story is read: 2026-12-02, 09:31 UTC.
READ_AT = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

#: The two needs of the reference story, in the order every surface lists them.
NEEDS = {16: "split", 15: "question"}

#: The command in each need's delivery window that answers it, by issue.
ANSWERS = {16: "  dev-org approve 16", 15: '  dev-org answer 15 "<your answer>"'}

#: A row of the log part of a delivery window: it starts with the time.
_LOG_ROW = re.compile(r"^\d\d:\d\d:\d\d ")

#: The reference story's records folder, which the voice tool reads.
SHOP = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"

_ISSUE_LINE = re.compile(r"^\S+ #(\d+) ")


def _listed(block: list[str]) -> list[int]:
    """The issue numbers a NEEDS YOU block lists, in its order."""
    return [int(found.group(1)) for found in map(_ISSUE_LINE.match, block) if found]


def test_status_counts_needs_first_and_lists_them_last(capsys: pytest.CaptureFixture[str]) -> None:
    """Line 1 and the NEEDS YOU header count two; the block comes last, after one blank line."""
    lines = _run_status(capsys)
    surface = "dev-org status"
    assert lines[0] == "2 need you", f"{surface}: line 1 does not count the two needs: {lines[0]!r}"
    block = _needs_block(lines)
    assert block[0] == "NEEDS YOU 2", f"{surface}: the NEEDS YOU line does not count two: {block[0]!r}"
    start = len(lines) - len(block)
    assert lines[start - 1] == "", f"{surface}: no blank line stands before NEEDS YOU"
    assert lines[start - 2] != "", f"{surface}: more than one blank line stands before NEEDS YOU"
    assert _listed(block) == list(NEEDS), f"{surface}: the needs are not listed last: {block}"
    assert block[-1].startswith("  dev-org "), f"{surface}: the view does not end on an answering command"


def _voice_say(state_dir: pathlib.Path) -> str:
    """What the voice tool ``devorg_needs_me`` says about the story's records."""
    service = LookService(fixture_dir=SHOP, state_dir=state_dir)
    answer = service.call("devorg_needs_me", {})
    numbers = [item.get("issue") for item in answer["data"]["items"]]
    assert numbers == list(NEEDS), f"voice devorg_needs_me: it does not hold the story's two needs: {numbers}"
    return build_say(answer)


def _assert_voice_counts_first(say: str) -> None:
    """The count is said before the first item is named, and every item follows it."""
    surface = "voice devorg_needs_me"
    count = say.find("2 things need you")
    assert count >= 0, f"{surface}: the answer does not say the count of two: {say!r}"
    for number in NEEDS:
        named = say.lower().find(f"issue {number}")
        assert named > count, f"{surface}: issue {number} is not named after the count: {say!r}"


def _need_records(issue: int, kind: str) -> list[LogRecord]:
    """The log of one delivery that waits on the operator: picked, started, then the ask."""
    picked: dict[str, object] = {"title": f"Issue {issue}", "priority": 2, "reason": "highest_priority"}
    started: dict[str, object] = {
        "engine": "opencode",
        "model": "m",
        "node": "local",
        "branch": f"devorg/{issue}",
        "of": 3,
        "failures": 0,
        "ends_by": "2026-12-02T08:19:30Z",
        "kept": None,
        "engine_session": None,
    }
    asked: dict[str, object] = {"kind": kind, "asks": '"Which way?"', "read_first": None, "answer_with": None}
    rows: list[tuple[str, dict[str, object], str]] = [
        ("delivery.picked", picked, "2026-12-02T07:49:00Z"),
        ("delivery.started", started, "2026-12-02T07:49:30Z"),
        ("operator.asked", asked, "2026-12-02T07:50:00Z"),
    ]
    return [
        make_record(event, "example/shop", payload, issue=issue, attempt=1, occurred_at=when)
        for event, payload, when in rows
    ]


def _assert_window_ends_on_needs(issue: int, kind: str) -> None:
    """The delivery window of one need ends on its needs block, which holds the answering command."""
    surface = f"tmux delivery window of #{issue}"
    lines = windows.render_delivery_window(
        windows.DeliveryInput(
            records=_need_records(issue, kind), issue=issue, width=60, height=21, read_at=READ_AT
        )
    )
    bars = [index for index, line in enumerate(lines) if line.startswith(f"-- #{issue} needs you")]
    assert bars, f"{surface}: it has no needs block: {lines}"
    after = lines[bars[0] :]
    assert not any(map(_LOG_ROW.match, after)), f"{surface}: a log row stands after its needs block: {after}"
    assert ANSWERS[issue] in after, f"{surface}: its needs block lacks the answering command: {after}"
    assert lines[-1].startswith("  dev-org "), f"{surface}: it does not end on a command: {lines[-1]!r}"


def test_voice_and_tmux_list_needs_last(tmp_path: pathlib.Path) -> None:
    """The voice answer counts the two needs before naming them; each window ends on its needs."""
    _assert_voice_counts_first(_voice_say(tmp_path))
    for issue, kind in NEEDS.items():
        _assert_window_ends_on_needs(issue, kind)
