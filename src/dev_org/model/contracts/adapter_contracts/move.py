"""The move step contract: move one symbol between modules and rewrite its imports (issue #3718).

The core names what a move is, never how a language does it (ADR-DEV-012):
move symbol NAME from module SOURCE to module TARGET, and say which files
changed. Each language's mover in ``agents/`` fills it in; a language without
one answers :data:`NO_MOVER`, and the engine moves the code by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from pathlib import Path

#: How a move ended: done, refused because the name is not in SOURCE, or no mover for the language.
MoveStatus = Literal["moved", "missing", "no_mover"]

MOVED: MoveStatus = "moved"
MISSING: MoveStatus = "missing"
NO_MOVER: MoveStatus = "no_mover"


@dataclass(frozen=True)
class MoveResult:
    """What one move did: its status, the files it changed (relative to the root), and why."""

    status: MoveStatus
    changed: tuple[str, ...] = ()
    reason: str = ""


class Mover(Protocol):
    """What the core needs from one language to move a symbol (issue #3718)."""

    name: str

    def move(self, root: Path, source: str, symbol: str, target: str) -> MoveResult:
        """Move ``symbol`` from module ``source`` to module ``target`` under ``root``.

        ``source`` and ``target`` are paths relative to ``root``. Nothing changes
        unless the status is :data:`MOVED`.
        """
        ...


__all__ = ["MISSING", "MOVED", "NO_MOVER", "MoveResult", "MoveStatus", "Mover"]
