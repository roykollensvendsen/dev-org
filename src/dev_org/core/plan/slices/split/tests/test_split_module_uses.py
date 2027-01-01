"""The issue splitter keeps to the modules it declares (issue #2672, MOD-R2).

Before, the folder that proposes and carries out the split of a too-large
issue had no ``module.toml``, so nothing checked what its files import.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

SPLIT = SRC / "core" / "plan" / "slices" / "split"
NAME = "dev_org.core.plan.slices.split"


def test_the_issue_splitter_declares_its_uses_and_keeps_to_them() -> None:
    modules = module_map.read_modules(SRC)
    splitter = next(module for module in modules if module.name == NAME)
    assert splitter.folder == SPLIT
    assert splitter.uses, "the issue splitter's module.toml lists no uses"
    assert undeclared_imports(SPLIT, modules) == []
    imported = imported_names(NAME, modules)
    listed = {use.module for use in splitter.uses}
    needed = {module for module in listed for name in imported if module_map.within(name, module)}
    assert listed == needed, "listed under uses, but no file of the issue splitter imports it"


def test_an_unlisted_import_from_the_issue_splitter_is_refused(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "split"
    sample.mkdir()
    shutil.copy(SPLIT / DECLARED_USES, sample / DECLARED_USES)
    (sample / "fine.py").write_text("from dev_org.model.names.labels import READY_LABEL\n")
    (sample / "stray.py").write_text("from dev_org.core.board.loop.limits import Limits\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        f"{NAME} (stray.py) imports dev_org.core.board.loop.limits.Limits, which it does not declare",
    ]
