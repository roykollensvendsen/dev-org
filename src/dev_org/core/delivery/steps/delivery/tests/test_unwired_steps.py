"""Finding a new module nothing imports gives the same answers in small steps (issue #2356).

These tests pin what ``unimported_modules`` reports for a new module that is
imported, one that is not, one only a test imports, and one reached by a
relative import, so splitting it into steps keeps every answer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.unwired import unimported_modules

if TYPE_CHECKING:
    import pathlib


def _tree(root: pathlib.Path, files: dict[str, str]) -> pathlib.Path:
    """Write a small source tree under ``root`` and return it."""
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def test_an_imported_new_module_is_not_reported(tmp_path: pathlib.Path) -> None:
    """A new module another source module imports is wired in."""
    root = _tree(
        tmp_path,
        {
            "src/dev_org/core/fresh.py": "X = 1\n",
            "src/dev_org/core/caller.py": "from dev_org.core import fresh\n",
        },
    )
    assert unimported_modules(root, ["src/dev_org/core/fresh.py"]) == ()


def test_a_new_module_nothing_imports_is_reported(tmp_path: pathlib.Path) -> None:
    """A new module no other source module imports is reported by its path."""
    root = _tree(tmp_path, {"src/dev_org/core/lonely.py": "X = 1\n"})
    assert unimported_modules(root, ["src/dev_org/core/lonely.py"]) == ("src/dev_org/core/lonely.py",)


def test_a_module_only_a_test_imports_is_reported(tmp_path: pathlib.Path) -> None:
    """An import from a test never counts as wiring a module in."""
    root = _tree(
        tmp_path,
        {
            "src/dev_org/core/tested.py": "X = 1\n",
            "src/dev_org/core/tests/test_tested.py": "import dev_org.core.tested\n",
            "tests/test_tested.py": "import dev_org.core.tested\n",
        },
    )
    added = ["src/dev_org/core/tested.py", "tests/test_tested.py"]
    assert unimported_modules(root, added) == ("src/dev_org/core/tested.py",)


def test_a_relative_import_wires_a_module_in(tmp_path: pathlib.Path) -> None:
    """``from . import x`` and ``from .x import y`` both count as importing the new module."""
    root = _tree(
        tmp_path,
        {
            "src/dev_org/core/pkg/__init__.py": "from . import near\n",
            "src/dev_org/core/pkg/near.py": "X = 1\n",
            "src/dev_org/core/pkg/far.py": "Y = 1\n",
            "src/dev_org/core/pkg/user.py": "from .far import Y\n",
        },
    )
    added = ["src/dev_org/core/pkg/near.py", "src/dev_org/core/pkg/far.py"]
    assert unimported_modules(root, added) == ()
