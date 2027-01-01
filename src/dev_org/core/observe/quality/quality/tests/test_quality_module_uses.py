"""The code-quality folder keeps to the modules it declares (issue #2757, MOD-R2).

Before, the folder that measures and grades the code had no ``module.toml``,
so nothing checked what its files import.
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

QUALITY = SRC / "core" / "observe" / "quality" / "quality"
NAME = "dev_org.core.observe.quality.quality"
BLOCK = [
    NAME,
    "  -> dev_org.model.contracts.adapter_contracts [module]",
    "  -> dev_org.core.generation.build.runner [module]",
    "  -> dev_org.foundation.support.graph [module]",
    "  -> dev_org.foundation.state.forms [module]",
]


def printed_block(text: str) -> list[str]:
    """The quality module's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(NAME)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def test_the_quality_code_declares_its_uses_and_keeps_to_them() -> None:
    modules = module_map.read_modules(SRC)
    quality = next(module for module in modules if module.name == NAME)
    assert quality.folder == QUALITY
    assert quality.uses, "the quality code's module.toml lists no uses"
    assert undeclared_imports(QUALITY, modules) == []
    imported = imported_names(NAME, modules)
    listed = {use.module for use in quality.uses}
    needed = {module for module in listed for name in imported if module_map.within(name, module)}
    assert listed == needed, "listed under uses, but no file of the quality code imports it"


def test_an_unlisted_import_from_the_quality_code_is_refused(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "quality"
    sample.mkdir()
    shutil.copy(QUALITY / DECLARED_USES, sample / DECLARED_USES)
    (sample / "fine.py").write_text(
        "from dev_org.model.contracts.adapter_contracts.language import FileFacts\n"
    )
    (sample / "stray.py").write_text("from dev_org.service.settings import Setting\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        f"{NAME} (stray.py) imports dev_org.service.settings.Setting, which it does not declare",
    ]


def test_the_quality_module_is_printed_with_what_it_uses(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The design note's copy is redrawn on main by the loop's upkeep, never by a delivery (issue #4315).
    assert cli.main(["modules"]) == 0
    assert printed_block(capsys.readouterr().out) == BLOCK
