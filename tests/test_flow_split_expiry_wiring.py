"""Issue #3972: the work loop ends a split hold that ran its time on every watch pass.

``test_flow_relief_split_hold.py`` proves what the expiry watch does; this
pins that the board loop's blockage check, the step it runs each cycle,
actually runs that watch on the loop's own trace and board.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.commands import work
from dev_org.loop_wiring import merge_pass as loop_merge_pass

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


#: The per-cycle step the board loop builds in the work command.
_BLOCKAGE_CHECK = "_blockage_check"


class _Spy:
    def __init__(self) -> None:
        self.steps = 0
        self.trace: object = None

    def step(self) -> list[str]:
        self.steps += 1
        return []


def test_each_loop_cycle_runs_the_split_hold_expiry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _Spy()

    def expiry(trace: Path, *_rest: object) -> _Spy:
        spy.trace = trace
        return spy

    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(loop_merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(work, "split_expiry_watch", expiry)

    blockage_check = getattr(work, _BLOCKAGE_CHECK)
    check = blockage_check("owner/repo", lambda _kind, _data: None, fetch=list)
    assert check() is False
    check()

    assert spy.steps == 2
    assert spy.trace == tmp_path / "follow.jsonl"
