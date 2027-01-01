"""The journal folder keeps to the modules it declares (issue #2714, MOD-R2).

Before, the folder that owns the journal's record shape and store had no
``module.toml``, so nothing checked what its files import.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

LOG = SRC / "core" / "observe" / "log" / "log"
NAME = "dev_org.core.observe.log.log"


def test_the_journal_declares_its_uses_and_keeps_to_them() -> None:
    modules = module_map.read_modules(SRC)
    journal = next(module for module in modules if module.name == NAME)
    assert journal.folder == LOG
    assert journal.uses, "the journal's module.toml lists no uses"
    assert [use.module for use in journal.uses] == [
        "dev_org.core.observe.log.log_catalogue",
        "dev_org.model.results.money",
        "dev_org.foundation.support.redaction",
        "dev_org.foundation.state.forms",
    ]
    assert undeclared_imports(LOG, modules) == []
    imported = imported_names(NAME, modules)
    listed = {use.module for use in journal.uses}
    needed = {module for module in listed for name in imported if module_map.within(name, module)}
    assert listed == needed, "listed under uses, but no file of the journal imports it"


def test_an_unlisted_import_from_the_journal_is_refused(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "log"
    sample.mkdir()
    shutil.copy(LOG / DECLARED_USES, sample / DECLARED_USES)
    (sample / "fine.py").write_text("from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE\n")
    (sample / "stray.py").write_text("from dev_org.service.settings import Setting\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        f"{NAME} (stray.py) imports dev_org.service.settings.Setting, which it does not declare",
    ]
