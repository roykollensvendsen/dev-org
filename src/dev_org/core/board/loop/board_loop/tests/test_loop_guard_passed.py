"""A loop notes in its own record that its start guard let it run (issue #5505).

The night watch fast-forwards the rig's checkout each round. On 28.12 it did
so while a fresh loop was still starting, and the loop's start guard read the
checkout halfway through the move and refused a loop that was current. The
loop now sets ``guard_passed`` in its ``loops/<pid>.json`` record once the
guard has passed, and the watch waits for that field. A refusing loop never
sets it.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop import BoardLoop, CheckoutStaleError, CheckoutStatus

if TYPE_CHECKING:
    from pathlib import Path


def _registered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the state folder at ``tmp_path`` and register this process as a loop."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    assert loop_handover.claim() is None
    return tmp_path / "loops" / f"{os.getpid()}.json"


def _loop(status: CheckoutStatus) -> BoardLoop:
    return BoardLoop(
        fetch=list, deliver=lambda _issue: None, on_event=lambda *_a: None, check_checkout=lambda: status
    )


def test_a_loop_past_its_start_guard_marks_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A current checkout passes the guard, and the record then says so."""
    record = _registered(tmp_path, monkeypatch)
    assert loop_handover.GUARD_PASSED not in json.loads(record.read_text(encoding="utf-8"))

    _loop(CheckoutStatus(head="abc1234", needed="abc1234", behind=False)).run(
        max_cycles=1, sleep=lambda _s: None
    )

    assert json.loads(record.read_text(encoding="utf-8"))[loop_handover.GUARD_PASSED] is True


def test_a_refusing_loop_never_marks_its_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stale checkout is refused, and the record stays without the field."""
    record = _registered(tmp_path, monkeypatch)

    with pytest.raises(CheckoutStaleError):
        _loop(CheckoutStatus(head="abc1234", needed="def5678", behind=True)).run(
            max_cycles=1, sleep=lambda _s: None
        )

    assert loop_handover.GUARD_PASSED not in json.loads(record.read_text(encoding="utf-8"))


def test_an_unregistered_loop_writes_no_record(tmp_path: Path) -> None:
    """Without a record there is nothing to mark, and none is made."""
    loop_handover.mark_guard_passed(tmp_path, pid=4242)

    assert not (tmp_path / "loops").exists()
