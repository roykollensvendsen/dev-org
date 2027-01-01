"""The runtime folder keeps to the modules it declares (issue #2957, MOD-R2).

Before, the folder that starts containers had no ``module.toml``, so nothing
checked what its files import. Since the pool of rented machines was removed
(issue #3084) it uses only the core's places values (issue #3473).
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

RUNTIME = SRC / "adapters" / "machines" / "runtime"
NAME = "dev_org.adapters.machines.runtime"
PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"
BLOCK = [NAME, "  -> dev_org.model.machines.places [module]"]


def printed_block(text: str) -> list[str]:
    """The runtime module's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(NAME)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def test_the_runtime_code_declares_its_uses_and_keeps_to_them() -> None:
    modules = module_map.read_modules(SRC)
    inside = [module for module in modules if module.folder.is_relative_to(RUNTIME)]
    assert [(module.name, module.folder) for module in inside] == [(NAME, RUNTIME)]
    assert undeclared_imports(RUNTIME, modules) == []
    imported = imported_names(NAME, modules)
    listed = {use.module for use in inside[0].uses}
    needed = {module for module in listed for name in imported if module_map.within(name, module)}
    assert listed == needed, "listed under uses, but no file of the runtime code imports it"


def test_an_unlisted_import_from_the_runtime_code_is_refused(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "runtime"
    sample.mkdir()
    shutil.copy(RUNTIME / DECLARED_USES, sample / DECLARED_USES)
    (sample / "fine.py").write_text("from dev_org.adapters.machines.runtime.places import Places\n")
    (sample / "stray.py").write_text("from dev_org.service.settings import Setting\n")
    refused = "imports dev_org.service.settings.Setting, which it does not declare"
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        f"dev_org.adapters.machines.runtime (stray.py) {refused}",
    ]


def test_the_module_page_shows_the_runtime_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["modules"]) == 0
    assert printed_block(capsys.readouterr().out) == BLOCK
    # Only the name is held on the page: main redraws the uses, never a delivery (issue #4315).
    assert printed_block(PAGE.read_text())[0] == NAME
