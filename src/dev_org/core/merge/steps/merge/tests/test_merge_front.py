"""The merge commands' one door to GitHub (issue #3510)."""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.merge.steps.merge import MergeFront, MergeService, MergeStateStore
from dev_org.core.observe.quality.quality import shortcuts
from dev_org.entries.commands import merge as merge_command

if TYPE_CHECKING:
    from pathlib import Path


class _Gateway:
    """A gateway double that records the auto-merges it disarms."""

    def __init__(self) -> None:
        self.disabled: list[str] = []

    def disable_auto_merge(self, *, pr: str) -> None:
        self.disabled.append(pr)


def test_the_door_without_an_adapter_disarms_nothing(tmp_path: Path) -> None:
    built: list[object] = []
    front: MergeFront[object] = MergeFront(open_adapter=lambda _repo: None, gateway_for=built.append)  # type: ignore[arg-type]
    assert front.disarm("owner/repo", MergeStateStore(tmp_path / "merge.json")) == []
    assert built == []


def test_the_door_builds_the_service_over_the_chosen_adapter(tmp_path: Path) -> None:
    gateway = _Gateway()
    seen: list[object] = []

    def gateway_for(adapter: object) -> _Gateway:
        seen.append(adapter)
        return gateway

    front = MergeFront(open_adapter=lambda repo: f"adapter:{repo}", gateway_for=gateway_for)  # type: ignore[arg-type]
    adapter = front.adapter("owner/repo")
    assert adapter == "adapter:owner/repo"
    service = front.service(adapter, MergeStateStore(tmp_path / "merge.json"))
    assert isinstance(service, MergeService)
    assert seen == ["adapter:owner/repo"]


def _imports(path: str) -> list[str]:
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_the_merge_command_holds_no_shortcut_into_an_adapter_layer() -> None:
    names = _imports(str(merge_command.__file__))
    layers = {name.split(".")[1] for name in names if name.startswith("dev_org.")}
    assert not layers & shortcuts.ADAPTERS


def test_the_merge_command_imports_no_adapter_and_uses_the_front_door() -> None:
    names = _imports(str(merge_command.__file__))
    assert not [
        n
        for n in names
        if n.startswith(
            ("dev_org.adapters.gateway", "dev_org.adapters.agents", "dev_org.service.loop.loop_wiring")
        )
    ]
    source = pathlib.Path(str(merge_command.__file__)).read_text(encoding="utf-8")
    # The command reads the door the command line built and handed in (issue #3322).
    assert "wiring.merge_parts().front" in source
    assert "merge_front(" in pathlib.Path(str(cli.__file__)).read_text(encoding="utf-8")
    assert "MergeService(" not in source
