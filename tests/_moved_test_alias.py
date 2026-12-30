"""Let an old ``tests.test_x`` import find a test file that moved to its module's folder.

On 30.12 most test files moved from ``tests/`` into ``src/dev_org/<module>/tests/``
(epic #5765). A pull request written before the move still imports a shared
fake as ``from tests.test_delivery import FakeBoard``. Without this, such a
pull request would merge green on its own base and turn main red. The finder
below loads the moved file under its new name and gives it the old name too.
It is a bridge for the pull requests open at the move; issue #6042 removes it.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from importlib.machinery import ModuleSpec
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
OLD = "tests."


class _MovedTests(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Find ``tests.test_x`` in a module's own tests folder when ``tests/`` has no such file."""

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,  # noqa: ARG002
        target: ModuleType | None = None,  # noqa: ARG002
    ) -> ModuleSpec | None:
        # Both ``tests.test_x`` and a bare ``test_x`` (found through the
        # ``tests`` entry of pytest's ``pythonpath``) name a file of ``tests/``.
        name = fullname.removeprefix(OLD)
        if "." in name:
            return None
        if not name.startswith("test_") or (ROOT / "tests" / f"{name}.py").exists():
            return None
        found = sorted((ROOT / "src").glob(f"dev_org/**/tests/{name}.py"))
        if len(found) != 1:
            return None
        return importlib.util.spec_from_loader(fullname, self, origin=str(found[0]))

    def create_module(self, spec: ModuleSpec) -> ModuleType:
        new = Path(spec.origin or "").with_suffix("").relative_to(ROOT / "src").as_posix().replace("/", ".")
        module = importlib.import_module(new)
        sys.modules[spec.name] = module
        return module

    def exec_module(self, module: ModuleType) -> None:
        """The moved module ran when it was imported under its new name."""


def install() -> None:
    """Put the finder after the normal ones, once."""
    if not any(isinstance(finder, _MovedTests) for finder in sys.meta_path):
        sys.meta_path.append(_MovedTests())
