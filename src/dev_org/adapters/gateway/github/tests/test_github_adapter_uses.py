"""The GitHub adapter declares what it uses and keeps to it (issue #2321, MOD-R2).

Before, ``dev-org modules`` printed ``uses (not yet declared)`` for the
adapter, so nothing stopped it from reaching up into the core.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports

from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

GITHUB = SRC / "adapters" / "gateway" / "github"


def test_the_github_adapter_declares_its_uses_and_keeps_to_them() -> None:
    declared = module_map.read_module(GITHUB / DECLARED_USES)
    assert declared.uses is not None
    assert undeclared_imports(GITHUB) == []


def test_an_import_the_github_adapter_does_not_declare_is_refused(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "github"
    sample.mkdir()
    (sample / DECLARED_USES).write_text((GITHUB / DECLARED_USES).read_text())
    (sample / "fine.py").write_text("from dev_org.model.names.branches import GENERATED_FILES\n")
    (sample / "bad.py").write_text("from dev_org.core.merge import service\n")
    assert undeclared_imports(sample, []) == [
        "dev_org.adapters.gateway.github (bad.py) imports dev_org.core.merge.service, which it does not declare",
    ]
