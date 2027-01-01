"""The merge commands' door works over any adapter the caller chooses (issue #3535, epic #3322).

The door in ``core/merge/front.py`` opens an adapter and builds the merge
service over the gateway contract. Here the caller chooses the local board
adapter instead of GitHub, with the real gateway service wrapped around it,
so the door is shown to need nothing from the GitHub adapter.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.steps.merge import MergeFront, MergeStateStore, front, make_merge_policy

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from dev_org.core.merge.steps.merge import MergeGateway


class _MergeDouble:
    """The pull request side of GitHub: one open pull request with auto-merge armed."""

    def __init__(self) -> None:
        self.disarmed: list[str] = []

    def list_open_prs(self) -> list[Mapping[str, object]]:
        return [{"number": "7", "auto_merge_armed": True}, {"number": "8"}]

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.disarmed.append(pr)


def _local_door(tmp_path: Path, merge: _MergeDouble, opened: list[str]) -> MergeFront[LocalBoardAdapter]:
    def open_adapter(repo: str) -> LocalBoardAdapter:
        opened.append(repo)
        return LocalBoardAdapter(board=LocalBoard(tmp_path / "board"))

    def gateway_for(adapter: LocalBoardAdapter) -> MergeGateway:
        return GatewayService(board=adapter, git=adapter, merge=merge, policy=make_merge_policy())  # type: ignore[arg-type]

    return MergeFront(open_adapter=open_adapter, gateway_for=gateway_for)


def test_the_door_disarms_through_the_local_board_adapter(tmp_path: Path) -> None:
    merge = _MergeDouble()
    opened: list[str] = []
    door = _local_door(tmp_path, merge, opened)

    disarmed = door.disarm("owner/repo", MergeStateStore(tmp_path / "merge.json"))

    assert opened == ["owner/repo"]
    assert disarmed == ["7"]
    assert merge.disarmed == ["7"]
    assert MergeStateStore(tmp_path / "merge.json").load().enabled is False


def test_the_door_imports_nothing_from_the_gateway() -> None:
    tree = ast.parse(pathlib.Path(str(front.__file__)).read_text(encoding="utf-8"))
    names = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert names
    assert not [name for name in names if name.startswith("dev_org.adapters.gateway")]
