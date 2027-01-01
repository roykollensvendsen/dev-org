"""What the loop's board reads rely on from the gateway contract (issue #3785, MOD-R4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.dependency_reads import closed_dependency_states
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.model.contracts.adapter_contracts.board import BoardAdapter

if TYPE_CHECKING:
    import subprocess
    from pathlib import Path

pytestmark = pytest.mark.contract("dev_org.adapters.gateway:gateway@1")


def test_the_local_board_answers_the_board_contract(tmp_path: Path) -> None:
    """A stored open issue comes back through the core's board contract, a done one does not."""
    board = LocalBoard(tmp_path)
    board.save_issue("7", {"external_id": "7", "title": "Open", "state": "Ready"})
    board.save_issue("8", {"external_id": "8", "title": "Shut", "state": "Done"})
    adapter = LocalBoardAdapter(board=board)
    assert isinstance(adapter, BoardAdapter)
    assert [row["external_id"] for row in adapter.fetch_changes()] == ["7"]


def test_no_dependency_numbers_need_no_board_read() -> None:
    """Asking for no dependency states runs nothing and gives nothing."""

    def refuse(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError

    assert closed_dependency_states("gh", "o/r", set(), run=refuse) == {}
