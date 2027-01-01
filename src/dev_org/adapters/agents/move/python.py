"""The Python mover of the move step, built on rope (issue #3718).

rope is a Python refactoring library: it moves a top-level function, class or
variable to another module and rewrites every import of it in the project.
It is the optional ``move`` extra, so it is loaded only when a move runs; without
it the mover answers that there is no mover, and the engine moves by hand.
"""

from __future__ import annotations

import importlib
import re
from typing import TYPE_CHECKING

from dev_org.adapters.agents.move import python_typing as move_python_typing
from dev_org.model.contracts.adapter_contracts.move import MISSING, MOVED, NO_MOVER, MoveResult

if TYPE_CHECKING:
    from pathlib import Path


def definition_offset(text: str, symbol: str) -> int | None:
    """Where the top-level definition of ``symbol`` starts its name in ``text``, or None."""
    name = re.escape(symbol)
    pattern = rf"^(?:(?:async\s+)?def|class)\s+({name})\b|^({name})\s*(?::[^=\n]*)?="
    match = re.search(pattern, text, re.MULTILINE)
    if match is None:
        return None
    return match.start(1) if match.group(1) else match.start(2)


class PythonMover:
    """Moves a Python symbol with rope and reports the files rope changed."""

    name = "python"

    def move(self, root: Path, source: str, symbol: str, target: str) -> MoveResult:
        """Move ``symbol`` from ``source`` to ``target``; nothing changes when it is missing."""
        source_file = root / source
        text = source_file.read_text(encoding="utf-8") if source_file.is_file() else ""
        offset = definition_offset(text, symbol)
        if offset is None:
            return MoveResult(MISSING, reason=f"{symbol} is not defined at the top of {source}")
        try:
            project_module = importlib.import_module("rope.base.project")
            move_module = importlib.import_module("rope.refactor.move")
        except ImportError:
            return MoveResult(NO_MOVER, reason="rope is not installed: install dev-org with the move extra")
        target_file = root / target
        target_file.touch(exist_ok=True)
        held = move_python_typing.bound_names(target_file.read_text(encoding="utf-8"))
        project = project_module.Project(str(root), ropefolder=None)
        try:
            mover = move_module.create_move(project, project.get_resource(source), offset)
            changes = mover.get_changes(project.get_resource(target))
            changed = tuple(sorted(resource.path for resource in changes.get_changed_resources()))
            project.do(changes)
        finally:
            project.close()
        moved = target_file.read_text(encoding="utf-8")
        kept = move_python_typing.restore(moved, move_python_typing.type_only_imports(text), held)
        target_file.write_text(kept, encoding="utf-8")
        return MoveResult(MOVED, changed)
