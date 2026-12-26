"""The follow folder keeps to the modules it declares (issue #2795, MOD-R2).

Before, the folder that follows a running delivery had no ``module.toml``,
so nothing checked what its files import.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org import cli
from dev_org.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

    import pytest

FOLLOW = SRC / "follow"
NAME = "dev_org.follow"
PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"


def unused_uses(module: module_map.Module) -> list[str]:
    """Each module listed under ``uses`` that no file of the module's folder imports."""
    imported = imported_names(module.name, [module])
    listed = [use.module for use in module.uses or ()]
    return [used for used in listed if not any(module_map.within(name, used) for name in imported)]


def printed_block(text: str) -> list[str]:
    """The follow module's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(NAME)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def _sample(tmp_path: pathlib.Path) -> pathlib.Path:
    """A copy of the follow folder, free to break."""
    return shutil.copytree(FOLLOW, tmp_path / "follow", ignore=shutil.ignore_patterns("__pycache__"))


def test_the_follow_code_lists_exactly_the_modules_it_imports(tmp_path: pathlib.Path) -> None:
    modules = module_map.read_modules(SRC)
    follow = next(module for module in modules if module.name == NAME)
    assert follow.folder == FOLLOW
    assert follow.uses, "the follow code's module.toml lists no uses"
    assert undeclared_imports(FOLLOW, modules) == []
    assert unused_uses(follow) == [], "listed under uses, but no file of the follow code imports it"

    declared = _sample(tmp_path) / DECLARED_USES
    declared.write_text(declared.read_text().replace("uses = [\n", 'uses = [\n    "dev_org.core.limits",\n'))
    assert unused_uses(module_map.read_module(declared)) == ["dev_org.core.limits"]


def test_an_unlisted_import_from_the_follow_code_is_refused(tmp_path: pathlib.Path) -> None:
    sample = _sample(tmp_path)
    (sample / "stray.py").write_text("from dev_org.core.limits import Limits\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        "dev_org.follow (stray.py) imports dev_org.core.limits.Limits, which it does not declare",
    ]


def test_the_follow_module_is_printed_and_shown_in_the_design_note(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The module list prints what the follow code declares, and the drawn page names it.

    The page is redrawn on main, never by a delivery (issue #4315), so only its
    heading for the follow code is held here, not each line under it (issue #4875).
    """
    assert cli.main(["modules"]) == 0
    printed = printed_block(capsys.readouterr().out)
    follow = module_map.read_module(FOLLOW / DECLARED_USES)
    assert printed[1:] == [f"  -> {use.module} [{use.label}]" for use in follow.uses or ()]
    assert "  -> dev_org.core.views [views@1]" in printed
    assert printed_block(PAGE.read_text(encoding="utf-8"))[0] == NAME
