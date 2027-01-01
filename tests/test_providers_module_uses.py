"""The provider folder keeps to the modules it declares (issue #2790, MOD-R2).

Before, the folder that talks to rented machines and hosted sandboxes had no
``module.toml``, so nothing checked what its files import.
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

PROVIDERS = SRC / "adapters" / "machines" / "providers"
NAME = "dev_org.adapters.machines.providers"
PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"
BLOCK = [
    NAME,
    "  -> dev_org.model.machines.machines_door [module]",
    "  -> dev_org.foundation.support.git_run [module]",
    "  -> dev_org.foundation.state.operation_journal [module]",
    "  -> dev_org.foundation.state.trace_records.rented_rows [module]",
]


def printed_block(text: str) -> list[str]:
    """The provider module's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(NAME)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def test_the_provider_code_declares_its_uses_and_keeps_to_them() -> None:
    modules = module_map.read_modules(SRC)
    # One declaration covers the whole folder, attestation/ and trajrl/ included.
    inside = [module for module in modules if module.folder.is_relative_to(PROVIDERS)]
    assert [(module.name, module.folder) for module in inside] == [(NAME, PROVIDERS)]
    uses = inside[0].uses
    assert uses, "the provider code's module.toml lists no uses"
    assert undeclared_imports(PROVIDERS, modules) == []
    imported = imported_names(NAME, modules)
    listed = {use.module for use in uses}
    needed = {module for module in listed for name in imported if module_map.within(name, module)}
    assert listed == needed, "listed under uses, but no file of the provider code imports it"


def test_an_unlisted_import_from_the_provider_code_is_refused(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "providers"
    sample.mkdir()
    shutil.copy(PROVIDERS / DECLARED_USES, sample / DECLARED_USES)
    (sample / "fine.py").write_text(
        "from dev_org.foundation.state.operation_journal import PostgresOperationJournal\n"
    )
    (sample / "stray.py").write_text("from dev_org.service.settings import Setting\n")
    for part in ("attestation", "trajrl"):
        (sample / part).mkdir()
        (sample / part / f"stray_{part}.py").write_text("from dev_org.service.settings import Setting\n")
    refused = "imports dev_org.service.settings.Setting, which it does not declare"
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        f"dev_org.adapters.machines.providers (stray_attestation.py) {refused}",
        f"dev_org.adapters.machines.providers (stray.py) {refused}",
        f"dev_org.adapters.machines.providers (stray_trajrl.py) {refused}",
    ]


def test_the_provider_module_is_printed_and_shown_in_the_design_note(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["modules"]) == 0
    assert printed_block(capsys.readouterr().out) == BLOCK
    # Only the name is held on the page: main redraws the uses, never a delivery (issue #4315).
    assert printed_block(PAGE.read_text())[0] == NAME
