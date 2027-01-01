"""The gateway keeps to the modules it declares (issue #2413).

Before, the gateway's ``module.toml`` named only the contract it provides, so
nothing checked what its files import. These tests hold its ``uses`` list to
the code: every dev_org import from the gateway folder must be listed, and an
unlisted one is refused.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import SRC, undeclared_imports

from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

GATEWAY = SRC / "adapters" / "gateway"


def test_the_gateway_declares_its_uses_and_keeps_to_them() -> None:
    modules = module_map.read_modules(SRC)
    gateway = next(module for module in modules if module.name == "dev_org.adapters.gateway")
    assert gateway.uses, "the gateway's module.toml lists no uses"
    assert undeclared_imports(GATEWAY, modules) == []


def test_an_unlisted_import_from_the_gateway_is_refused(tmp_path: pathlib.Path) -> None:
    folder = tmp_path / "gateway"
    folder.mkdir()
    shutil.copy(GATEWAY / "module.toml", folder / "module.toml")
    (folder / "stray.py").write_text("from dev_org.core.board.loop.limits import Limits\n")
    offenders = undeclared_imports(folder, module_map.read_modules(SRC))
    assert offenders == [
        "dev_org.adapters.gateway (stray.py) imports dev_org.core.board.loop.limits.Limits, which it does not declare",
    ]
