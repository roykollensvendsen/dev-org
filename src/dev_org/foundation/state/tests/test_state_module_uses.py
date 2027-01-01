"""The stored-records layer declares that it uses nothing and keeps to it (issue #2494, MOD-R2).

Before, the state folder had no declaration, so ``dev-org modules`` did not
list it and nothing stopped it from reaching up into another module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports

from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

STATE = SRC / "foundation" / "state"


def test_the_state_folder_declares_no_uses_and_keeps_to_that() -> None:
    declared = module_map.read_module(STATE / DECLARED_USES)
    assert declared.name == "dev_org.foundation.state"
    assert declared.uses == ()
    assert "dev_org.foundation.state" in {module.name for module in module_map.read_modules(SRC)}
    assert undeclared_imports(STATE) == []


def test_an_import_from_the_state_folder_into_another_module_is_refused(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "state"
    sample.mkdir()
    (sample / DECLARED_USES).write_text((STATE / DECLARED_USES).read_text())
    (sample / "fine.py").write_text("from dev_org.foundation.state import forms\n")
    (sample / "bad.py").write_text(
        "from dev_org.service.settings import keys\nimport dev_org.core.board.loop.limits\n"
    )
    assert undeclared_imports(sample, []) == [
        "dev_org.foundation.state (bad.py) imports dev_org.core.board.loop.limits, which it does not declare",
        "dev_org.foundation.state (bad.py) imports dev_org.service.settings.keys, which it does not declare",
    ]
