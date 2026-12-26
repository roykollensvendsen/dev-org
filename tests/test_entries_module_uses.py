"""The two entries keep to the modules they declare (issue #3044, MOD-R2).

Other programs reach dev-org through the MCP entry and the REST entry. Before,
neither folder had a ``module.toml``, so a new coupling got in unseen.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest
from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org import cli
from dev_org.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"
#: Each entry's folder, with the other entry's.
ENTRIES = [("mcp", "rest"), ("rest", "mcp")]


def _unused_uses(module: module_map.Module) -> list[str]:
    """Each module listed under ``uses`` that no file of the module's folder imports."""
    imported = imported_names(module.name, [module])
    listed = [use.module for use in module.uses or ()]
    return [used for used in listed if not any(module_map.within(name, used) for name in imported)]


def _printed_block(text: str, name: str) -> list[str]:
    """The module's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(name)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


@pytest.mark.parametrize("entry", ["mcp", "rest"])
def test_each_entry_lists_exactly_the_modules_it_imports(entry: str) -> None:
    declared = module_map.read_module(SRC / entry / DECLARED_USES)
    assert declared.name == f"dev_org.{entry}"
    assert declared.uses, "the entry's module.toml lists no uses"
    assert undeclared_imports(SRC / entry) == []
    assert _unused_uses(declared) == [], "listed under uses, but no file of the entry imports it"


@pytest.mark.parametrize(("entry", "other"), ENTRIES)
def test_an_undeclared_import_is_refused(entry: str, other: str, tmp_path: pathlib.Path) -> None:
    declared = module_map.read_module(SRC / entry / DECLARED_USES)
    assert not [use for use in declared.uses or () if module_map.within(use.module, f"dev_org.{other}")]

    sample = shutil.copytree(SRC / entry, tmp_path / entry, ignore=shutil.ignore_patterns("__pycache__"))
    (sample / "stray.py").write_text(
        f"from dev_org.core.limits import Limits\nfrom dev_org.{other} import service\n"
    )
    assert undeclared_imports(sample) == [
        f"dev_org.{entry} (stray.py) imports dev_org.core.limits.Limits, which it does not declare",
        f"dev_org.{entry} (stray.py) imports dev_org.{other}.service, which it does not declare",
    ]


def test_both_entries_print_the_entry_service_and_the_page_lists_them(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each entry's printed uses name its own entry service, never the loop's (issue #4487).

    The design note is redrawn on main by the loop's upkeep, not by a delivery
    (issue #4315), so it must list both entries but may lag their arrows.
    """
    assert cli.main(["modules"]) == 0
    printed = capsys.readouterr().out
    page = PAGE.read_text()
    for entry in ("mcp", "rest"):
        block = _printed_block(printed, f"dev_org.{entry}")
        assert "  -> dev_org.entry_service [module]" in block
        assert "  -> dev_org.service [module]" not in block
        assert _printed_block(page, f"dev_org.{entry}")
