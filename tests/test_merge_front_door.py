"""The merge command and the loop's merge pass share one door to the board (issue #3832, epic #3322).

The merge command imports no adapter, so the quality measure counts no
shortcut in it. The door builds a merge service over whatever adapter the
caller chooses; here that is the local file board, with the real gateway
service around it, and the loop's own pass opens its adapter through the
same door.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.steps.merge import MergeFront, MergeStateStore, make_merge_policy
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from dev_org.core.merge.steps.merge import MergeGateway

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


class _PullRequests:
    """The pull request side of a board: one open pull request, armed for auto-merge."""

    def __init__(self) -> None:
        self.disarmed: list[str] = []

    def list_open_prs(self) -> list[Mapping[str, object]]:
        return [{"number": "7", "auto_merge_armed": True}]

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.disarmed.append(pr)


def _imports(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]


def test_the_merge_command_has_no_shortcut(tmp_path: Path) -> None:
    assert not [
        name
        for name in _imports(SRC / "entries" / "commands" / "merge" / "__init__.py")
        if name.startswith("dev_org.adapters.gateway")
    ]
    root = tmp_path / "dev_org"
    for name in (
        "__init__.py",
        "entries/__init__.py",
        "entries/commands/__init__.py",
        "entries/commands/merge/__init__.py",
    ):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text((SRC / name).read_text(encoding="utf-8"), encoding="utf-8")
    for stub in (
        "adapters/__init__.py",
        "adapters/gateway/__init__.py",
        "adapters/gateway/github/__init__.py",
        "service/__init__.py",
        "service/loop/__init__.py",
        "service/loop/loop_wiring/__init__.py",
    ):
        (root / stub).parent.mkdir(parents=True, exist_ok=True)
        (root / stub).write_text("", encoding="utf-8")
    modules = {m["module"]: m for m in quality.measure(root, None, adapter=PythonAdapter())["modules"]}
    assert modules["entries.commands.merge"]["shortcut_lines"] == []


def test_the_merge_front_door_works_on_a_local_board(tmp_path: Path) -> None:
    pulls, opened = _PullRequests(), []

    def open_adapter(repo: str) -> LocalBoardAdapter:
        opened.append(repo)
        return LocalBoardAdapter(board=LocalBoard(tmp_path / "board"))

    def gateway_for(adapter: LocalBoardAdapter) -> MergeGateway:
        return GatewayService(board=adapter, git=adapter, merge=pulls, policy=make_merge_policy())  # type: ignore[arg-type]

    door = MergeFront(open_adapter=open_adapter, gateway_for=gateway_for)
    adapter = door.adapter("owner/repo")
    assert adapter is not None
    store = MergeStateStore(tmp_path / "merge.json")
    service = door.service(adapter, store, delivery_running=lambda _issue: False)

    assert service.disable() == ["7"]
    assert opened == ["owner/repo"]
    assert pulls.disarmed == ["7"]
    assert MergeStateStore(tmp_path / "merge.json").load().enabled is False


def test_the_loop_merge_pass_opens_its_adapter_through_the_door() -> None:
    door = merge_pass.loop_merge_front(lambda **_keys: None)  # type: ignore[arg-type]
    assert isinstance(door, MergeFront)
    assert "door.service(adapter, store" in pathlib.Path(str(merge_pass.__file__)).read_text(encoding="utf-8")
