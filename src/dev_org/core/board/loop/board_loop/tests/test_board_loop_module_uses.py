"""The board loop keeps to the modules it declares (issue #2872, MOD-R2).

Before, the folder that picks the next issue, runs the lanes and counts
failures had no ``module.toml``, so nothing checked what its files import.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org import cli
from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

    import pytest

BOARD_LOOP = SRC / "core" / "board" / "loop" / "board_loop"
NAME = "dev_org.core.board.loop.board_loop"
PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"


def unused_uses(module: module_map.Module) -> list[str]:
    """Each module listed under ``uses`` that no file of the module's folder imports."""
    imported = imported_names(module.name, [module])
    listed = [use.module for use in module.uses or ()]
    return [used for used in listed if not any(module_map.within(name, used) for name in imported)]


def printed_block(text: str) -> list[str]:
    """The board loop's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(NAME)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def _sample(tmp_path: pathlib.Path) -> pathlib.Path:
    """A copy of the board loop's folder, free to break."""
    return shutil.copytree(BOARD_LOOP, tmp_path / "board_loop", ignore=shutil.ignore_patterns("__pycache__"))


def test_the_board_loop_lists_exactly_the_modules_it_imports(tmp_path: pathlib.Path) -> None:
    modules = module_map.read_modules(SRC)
    board_loop = next(module for module in modules if module.name == NAME)
    assert board_loop.folder == BOARD_LOOP
    assert undeclared_imports(BOARD_LOOP, modules) == []
    assert unused_uses(board_loop) == [], "listed under uses, but no file of the board loop imports it"

    declared = _sample(tmp_path) / DECLARED_USES
    text = declared.read_text()
    declared.write_text(text.replace("uses = [\n", 'uses = [\n    "dev_org.model.results.money",\n'))
    assert unused_uses(module_map.read_module(declared)) == ["dev_org.model.results.money"]
    declared.write_text(text.replace('    "dev_org.core.board.loop.limits",\n', ""))
    missing = undeclared_imports(declared.parent, modules)
    assert missing, "an import whose entry was taken off the list is not refused"
    assert all(" imports dev_org.core.board.loop.limits." in line for line in missing)


def test_an_unlisted_import_from_the_board_loop_is_refused(tmp_path: pathlib.Path) -> None:
    sample = _sample(tmp_path)
    (sample / "stray.py").write_text("from dev_org.service.settings import Setting\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        f"{NAME} (stray.py) imports dev_org.service.settings.Setting, which it does not declare",
    ]


def test_the_board_loop_module_is_printed_and_shown_in_the_design_note(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The page's list is redrawn on main, never by a delivery (issue #4315); only its entry is checked."""
    assert cli.main(["modules"]) == 0
    printed = printed_block(capsys.readouterr().out)
    assert "  -> dev_org.model.board.board [module]" in printed
    assert printed_block(PAGE.read_text())[0] == NAME
