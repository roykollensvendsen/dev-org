"""The lessons code keeps to the one module it declares (issue #3074, MOD-R2).

dev-org keeps short lessons from earlier work in ``dev_org.knowledge``. Before,
the folder had no ``module.toml``, so a new coupling got in unseen.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports

from dev_org.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

FOLDER = SRC / "knowledge"


def test_the_lessons_code_declares_its_one_use() -> None:
    declared = module_map.read_module(FOLDER / DECLARED_USES)
    assert declared.name == "dev_org.knowledge"
    assert [use.module for use in declared.uses or ()] == ["dev_org.state.models"]
    assert undeclared_imports(FOLDER) == []


def test_an_undeclared_import_is_refused(tmp_path: pathlib.Path) -> None:
    sample = shutil.copytree(FOLDER, tmp_path / "knowledge", ignore=shutil.ignore_patterns("__pycache__"))
    (sample / "stray.py").write_text("from dev_org.state.store import Store\n")
    assert undeclared_imports(sample) == [
        "dev_org.knowledge (stray.py) imports dev_org.state.store.Store, which it does not declare",
    ]
