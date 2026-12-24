"""The view's tests measure code through the language door, never an adapter (issue #3693).

Epic #3322 asks that the terminal view import no adapter directly. The view's
tests that hold a function within complexity ten, or measure the view's own
package, take :func:`complexity` and :func:`python_adapter` from here; both come
through :mod:`dev_org.quality_reading`, the language door of issue #3572.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import quality_reading

if TYPE_CHECKING:
    import ast

    from dev_org.core.adapter_contracts.language import LanguageAdapter


def complexity(func: ast.AST) -> int:
    """The complexity of one function, as the quality ratchet counts it."""
    return quality_reading.complexity(func)


def python_adapter() -> LanguageAdapter:
    """The adapter that reads a Python package, as ``dev-org quality`` measures dev-org."""
    return quality_reading.python_adapter()
