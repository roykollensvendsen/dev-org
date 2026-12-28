"""The guard that stops a test run which checks another checkout's code (issue #5503).

A delivery's working copy had no pytest of its own, so ``uv run pytest`` fell
back to a pytest from another checkout's environment, and that pytest imported
``dev_org`` from the other checkout's ``src/``. The tests passed on code the
delivery never changed, and CI went red on PR #5496. This plugin refuses such a
run at once and names both folders.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import dev_org

#: The checkout this tests folder belongs to.
CHECKOUT = Path(__file__).resolve().parents[1]


def foreign_source(package_file: str, checkout: Path) -> str | None:
    """Why a package loaded from ``package_file`` is not ``checkout``'s own; None when it is."""
    own = (checkout / "src").resolve()
    loaded = Path(package_file).resolve().parent
    if loaded.is_relative_to(own):
        return None
    return f"dev_org was imported from {loaded}, not from this checkout's own source {own}"


def pytest_configure() -> None:
    """Stop the run before any test when ``dev_org`` comes from outside this checkout."""
    problem = foreign_source(dev_org.__file__, CHECKOUT)
    if problem:
        raise pytest.UsageError(problem)
