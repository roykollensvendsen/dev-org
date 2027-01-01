"""The language adapter contract: the facts the quality measure reads from source files.

The core defines what it needs from a language (ADR-DEV-040, ADR-DEV-043);
each language adapter in ``agents/`` fits it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class FunctionFacts:
    """One function as a language adapter reads it (ADR-DEV-040); None is not measured."""

    name: str
    lines: int
    body_lines: int | None
    complexity: int | None
    arguments: int | None
    flag_arguments: int | None


@dataclass(frozen=True)
class ClassFacts:
    """One class: its name and whether it is abstract (None when the adapter cannot tell)."""

    name: str
    abstract: bool | None


@dataclass(frozen=True)
class Unit:
    """One function or method for the job count (issue #1697): its name, lines, and the names it shares.

    ``shares`` holds the fields, module variables and functions it uses, and
    its own name, so two units that share one name belong together.
    """

    name: str
    lines: int
    shares: frozenset[str]


@dataclass(frozen=True)
class FileFacts:
    """The neutral facts of one source file; ``functions`` or ``imports`` None is not measured.

    ``path`` is relative to the measured root. Each import is the dotted name
    inside the root, its root package left off (``core.board.Board``).
    """

    path: str
    lines: int
    functions: tuple[FunctionFacts, ...] | None
    classes: tuple[ClassFacts, ...] | None
    imports: tuple[str, ...] | None
    #: Complexity rules switched off by hand in the file (issue #2085); None when not counted.
    noqa: int | None = None
    #: The line of each entry of ``imports``, in the same order (issue #2509); None when not known.
    import_lines: tuple[int, ...] | None = None
    #: The dotted names imported only for type checking, which ``imports`` leaves out (issue #3095);
    #: None when not known.
    type_imports: tuple[str, ...] | None = None
    #: The dotted names loaded by a literal name at run time, as ``importlib.import_module("pkg.x")``,
    #: which ``imports`` leaves out (issue #5703); None when not known.
    dynamic_imports: tuple[str, ...] | None = None


@runtime_checkable
class LanguageAdapter(Protocol):
    """What the quality measure needs from one language (ADR-DEV-040, issue #1686)."""

    name: str

    def files(self, root: Path) -> list[Path]:
        """Every source file under ``root`` the adapter reads, tests left out."""
        ...

    def read(self, root: Path, path: Path) -> FileFacts:
        """The facts of one file under ``root``."""
        ...


__all__ = ["ClassFacts", "FileFacts", "FunctionFacts", "LanguageAdapter", "Unit"]
