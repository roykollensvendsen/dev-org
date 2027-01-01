"""The lessons code keeps to the one module it declares (issue #3074, MOD-R2).

dev-org keeps short lessons from earlier work in ``dev_org.foundation.support.knowledge``. Before,
the folder had no ``module.toml``, so a new coupling got in unseen.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports

from dev_org import cli
from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

    import pytest

FOLDER = SRC / "foundation" / "support" / "knowledge"
PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"


def test_the_lessons_code_declares_its_one_use() -> None:
    declared = module_map.read_module(FOLDER / DECLARED_USES)
    assert declared.name == "dev_org.foundation.support.knowledge"
    assert [use.module for use in declared.uses or ()] == ["dev_org.foundation.state.models"]
    assert undeclared_imports(FOLDER) == []


def test_an_undeclared_import_is_refused(tmp_path: pathlib.Path) -> None:
    sample = shutil.copytree(FOLDER, tmp_path / "knowledge", ignore=shutil.ignore_patterns("__pycache__"))
    (sample / "stray.py").write_text("from dev_org.foundation.state.store import Store\n")
    assert undeclared_imports(sample) == [
        (
            "dev_org.foundation.support.knowledge (stray.py) imports dev_org.foundation.state.store.Store, "
            "which it does not declare"
        ),
    ]


def _printed_block(text: str) -> list[str]:
    """The lessons module's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index("dev_org.foundation.support.knowledge")
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def test_the_design_note_shows_the_lessons_code_as_printed(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["modules"]) == 0
    block = _printed_block(capsys.readouterr().out)
    assert block == ["dev_org.foundation.support.knowledge", "  -> dev_org.foundation.state.models [module]"]
    # Only the name is held on the page: main redraws the uses, never a delivery (issue #4315).
    assert _printed_block(PAGE.read_text())[0] == "dev_org.foundation.support.knowledge"
