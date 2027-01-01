"""The policy folder keeps to the modules it declares (issue #2785, MOD-R2).

Before, the folder that decides who may do what had no ``module.toml``, so
nothing stopped it from depending on the code it is meant to judge.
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

POLICY = SRC / "foundation" / "policy"
NAME = "dev_org.foundation.policy"


def unused_uses(module: module_map.Module) -> list[str]:
    """Each module listed under ``uses`` that no file of the module's folder imports."""
    imported = imported_names(module.name, [module])
    listed = [use.module for use in module.uses or ()]
    return [used for used in listed if not any(module_map.within(name, used) for name in imported)]


def _sample(tmp_path: pathlib.Path) -> pathlib.Path:
    """A copy of the policy folder, free to break."""
    return shutil.copytree(POLICY, tmp_path / "policy", ignore=shutil.ignore_patterns("__pycache__"))


def test_the_policy_declares_its_uses_and_they_are_printed(capsys: pytest.CaptureFixture[str]) -> None:
    modules = module_map.read_modules(SRC)
    policy = next(module for module in modules if module.name == NAME)
    assert policy.folder == POLICY
    assert policy.uses == (module_map.Use("dev_org.foundation.state.models"),)
    assert undeclared_imports(POLICY, modules) == []
    assert unused_uses(policy) == []
    assert cli.main(["modules"]) == 0
    assert (
        "\ndev_org.foundation.policy\n  -> dev_org.foundation.state.models [module]\ndev_org."
        in capsys.readouterr().out
    )


def test_an_unlisted_import_and_an_unused_listed_module_are_refused(tmp_path: pathlib.Path) -> None:
    sample = _sample(tmp_path)
    (sample / "stray.py").write_text("from dev_org.service.settings import Setting\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        "dev_org.foundation.policy (stray.py) imports dev_org.service.settings.Setting, which it does not declare",
    ]

    declared = sample / DECLARED_USES
    declared.write_text(
        declared.read_text().replace("uses = [\n", 'uses = [\n    "dev_org.model.names.labels",\n')
    )
    assert unused_uses(module_map.read_module(declared)) == ["dev_org.model.names.labels"]
