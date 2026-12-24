"""Chooses the language adapter ``dev-org quality`` measures a checkout with (issue #3377, issue #3600).

``dev-org quality`` measures through the ``LanguageAdapter`` contract only
(ADR-DEV-012). Choosing the adapter for a checkout, and the few calls that only
one language has (the Rust crate's source folder and coverage report, the
Python job units and sentences, the Python measure of one function), live
here in the service layer, so no command file imports an adapter. A Rust
project (a ``Cargo.toml``, no ``pyproject.toml`` and no ``src/dev_org``) is
measured as Rust, every other checkout as Python.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.agents import quality_python, quality_python_jobs, quality_rust_coverage
from dev_org.agents.move_python import PythonMover
from dev_org.agents.quality_python import PythonAdapter
from dev_org.agents.quality_rust import RustAdapter, source_dir
from dev_org.core.cargo_results import is_crate_checkout

if TYPE_CHECKING:
    import ast
    from pathlib import Path

    from dev_org.core.adapter_contracts.language import LanguageAdapter, Unit
    from dev_org.core.adapter_contracts.move import Mover


def is_rust(checkout: Path) -> bool:
    """Whether ``checkout`` is a Rust project, by the engine brief's rule, and holds no dev-org source.

    The rule is :func:`dev_org.core.cargo_results.is_crate_checkout`: a ``Cargo.toml``
    at the root and no ``pyproject.toml`` (issue #3225).
    """
    return is_crate_checkout(checkout)


def adapter_for(checkout: Path) -> LanguageAdapter:
    """The one place the command picks the language adapter that measures ``checkout`` (issue #3225).

    A Rust project is read by :class:`RustAdapter`, every other checkout by
    :class:`PythonAdapter`; the command only knows the contract (ADR-DEV-012).
    """
    return RustAdapter() if is_rust(checkout) else PythonAdapter()


def mover_for(checkout: Path) -> Mover:
    """The mover of ``checkout``'s language, picked by the same rule (issue #3718).

    A Rust project gets :class:`RustAdapter`, which answers that it has no mover;
    every other checkout gets :class:`PythonMover`, built on rope.
    """
    return RustAdapter() if is_rust(checkout) else PythonMover()


def python_adapter() -> LanguageAdapter:
    """The Python adapter, for a caller that measures a Python package by name (issue #3693)."""
    return PythonAdapter()


def complexity(func: ast.AST) -> int:
    """The complexity of one Python function as the quality ratchet counts it (issue #3693)."""
    return quality_python.complexity(func)


def is_rust_adapter(adapter: LanguageAdapter) -> bool:
    """Whether ``adapter`` is the Rust one, told by its name."""
    return adapter.name == RustAdapter.name


def rust_source(checkout: Path) -> Path:
    """The source folder of the Rust crate at ``checkout``."""
    return source_dir(checkout)


def rust_coverage(checkout: Path) -> dict[str, Any] | None:
    """The coverage of the Rust crate at ``checkout``, from its ``cargo llvm-cov`` report."""
    return quality_rust_coverage.read(checkout)


def job_units(root: Path, paths: list[Path]) -> dict[str, list[Unit]]:
    """The job units of each Python file under ``root``."""
    return quality_python_jobs.file_units(root, paths)


def job_sentence(root: Path, module: str) -> str:
    """The sentence that states the job of one Python module under ``root``."""
    return quality_python_jobs.job_sentence(root, module)
