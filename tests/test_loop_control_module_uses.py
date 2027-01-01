"""Loop control keeps to the modules it declares (issue #3023, MOD-R2).

Before, the folder that starts, stops and restarts the loop had no
``module.toml``, so only its imports of the attempts were checked.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest
from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org import cli
from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

LOOP_CONTROL = SRC / "service" / "loop" / "loop_control"
NAME = "dev_org.service.loop.loop_control"
PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"


def _declared() -> module_map.Module:
    """What the folder's ``module.toml`` declares."""
    return module_map.read_module(LOOP_CONTROL / DECLARED_USES)


def unused_uses(module: module_map.Module) -> list[str]:
    """Each module listed under ``uses`` that no file of the module's folder imports."""
    imported = imported_names(module.name, [module])
    listed = [use.module for use in module.uses or ()]
    return [used for used in listed if not any(module_map.within(name, used) for name in imported)]


def printed_block(text: str) -> list[str]:
    """Loop control's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(NAME)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def test_loop_control_lists_exactly_the_modules_it_imports() -> None:
    declared = _declared()
    assert declared.name == NAME
    assert undeclared_imports(LOOP_CONTROL) == []
    assert unused_uses(declared) == [], "listed under uses, but no file of loop control imports it"


@pytest.mark.parametrize("module", ["dev_org.attempts", "dev_org.service", "dev_org.core.log"])
def test_an_import_loop_control_does_not_declare_is_refused(tmp_path: pathlib.Path, module: str) -> None:
    assert module not in [use.module for use in _declared().uses or ()]

    sample = shutil.copytree(LOOP_CONTROL, tmp_path / "loop_control")
    (sample / "stray.py").write_text(f"import {module}\n", encoding="utf-8")
    assert undeclared_imports(sample) == [
        f"{NAME} (stray.py) imports {module}, which it does not declare",
    ]


def test_loop_control_is_printed_and_shown_in_the_design_note(capsys: pytest.CaptureFixture[str]) -> None:
    """The module list prints what loop control declares, and the drawn page names it.

    The page is redrawn on main, never by a delivery (issue #4315), so only its
    heading for loop control is held here, not each line under it.
    """
    assert cli.main(["modules"]) == 0
    printed = printed_block(capsys.readouterr().out)
    assert printed[1:] == [f"  -> {use.module} [{use.label}]" for use in _declared().uses or ()]
    assert printed_block(PAGE.read_text(encoding="utf-8"))[0] == NAME
