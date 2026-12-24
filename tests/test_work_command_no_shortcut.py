"""The work command reaches GitHub only through the loop wiring (issue #3651)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.commands import work
from dev_org.core.quality import shortcuts
from dev_org.core.review_retry import ReviewRetry
from dev_org.loop_wiring import handback
from dev_org.service import BoardLoop


def _imports(path: str) -> list[str]:
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    froms = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    return names + froms


def test_the_work_command_holds_no_shortcut_into_an_adapter_layer() -> None:
    names = _imports(str(work.__file__))
    layers = {name.split(".")[1] for name in names if name.startswith("dev_org.")}
    assert not layers & shortcuts.ADAPTERS
    assert not [name for name in names if name.startswith("dev_org.gateway")]


def test_the_work_command_takes_its_hand_back_steps_from_the_loop_wiring() -> None:
    loop = BoardLoop(fetch=list, deliver=lambda _issue: "", on_event=lambda _t, _p: None)
    work.wire_steps(loop, "owner/repo")
    assert isinstance(loop.review_retry, ReviewRetry)
    assert "loop_handback" in work.wire_steps.__code__.co_names
    assert "dev_org.gateway.github_sent_back" in _imports(str(handback.__file__))
