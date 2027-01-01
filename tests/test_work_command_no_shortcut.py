"""The work command reaches GitHub only through the loop wiring (issue #3651)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import ReviewRetry
from dev_org.core.observe.quality.quality import shortcuts
from dev_org.entries.commands import work
from dev_org.service.loop.loop_wiring import handback


def _imports(path: str) -> list[str]:
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    froms = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    return names + froms


def test_the_work_command_holds_no_shortcut_into_an_adapter_layer() -> None:
    names = _imports(str(work.__file__))
    # The adapter layers sit in the adapters folder since the folder move (ADR-DEV-047).
    layers = {name.split(".")[2] for name in names if name.startswith("dev_org.adapters.")}
    assert not layers & shortcuts.ADAPTERS
    assert not [name for name in names if name.startswith("dev_org.adapters.gateway")]


def _core_imports(path: str) -> list[str]:
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    targets = [
        f"{node.module}.{alias.name}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    ]
    plain = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    return [name for name in targets + plain if name.startswith("dev_org.core.")]


#: The core modules the work command may read without a door. The board loop
#: is less stable than any door that only hands it on, so a door would break
#: the stable-dependencies rule; the work command builds the loop (issue #5088). The flow watch has no door
#: any more: the command reads its merge rate from the flow folder itself.
_NO_DOOR = {"board_loop", "flow"}


def _is_door(part: str) -> bool:
    """Whether the work command may import from the core module named ``part``."""
    return part.endswith("_door") or part in _NO_DOOR


def test_the_work_command_imports_only_doors() -> None:
    """Every core name the work command takes comes through a door (issue #3939).

    The module a name is taken from is the part before the name: the core's
    modules sit in area and domain folders since the folder move (ADR-DEV-047).
    """
    imports = _core_imports(str(work.__file__))
    shortcuts_left = [name for name in imports if not _is_door(name.rsplit(".", 2)[-2])]
    assert imports
    assert not shortcuts_left, "take these through a core door: " + ", ".join(shortcuts_left)


def test_the_work_command_takes_its_hand_back_steps_from_the_loop_wiring() -> None:
    loop = BoardLoop(fetch=list, deliver=lambda _issue: "", on_event=lambda _t, _p: None)
    work.wire_steps(loop, "owner/repo")
    assert isinstance(loop.review_retry, ReviewRetry)
    assert "loop_handback" in work.wire_steps.__code__.co_names
    assert "dev_org.adapters.gateway.github_sent_back" in _imports(str(handback.__file__))
