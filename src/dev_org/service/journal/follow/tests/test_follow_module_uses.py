"""The follow folder keeps to the modules it declares (issue #2795, MOD-R2).

Before, the folder that follows a running delivery had no ``module.toml``,
so nothing checked what its files import.
"""

from __future__ import annotations

import re
import shutil
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org import cli
from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

    import pytest

FOLLOW = SRC / "service" / "journal" / "follow"
NAME = "dev_org.service.journal.follow"
PAGE = SRC.parent.parent / "docs" / "design" / "module-map.md"


def unused_uses(module: module_map.Module) -> list[str]:
    """Each module listed under ``uses`` that no file of the module's folder imports."""
    imported = imported_names(module.name, [module])
    listed = [use.module for use in module.uses or ()]
    return [used for used in listed if not any(module_map.within(name, used) for name in imported)]


def printed_block(text: str) -> list[str]:
    """The follow module's name and the indented lines under it."""
    lines = text.splitlines()
    start = lines.index(NAME)
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith("  "))
    return lines[start:end]


def _sample(tmp_path: pathlib.Path) -> pathlib.Path:
    """A copy of the follow folder, free to break."""
    return shutil.copytree(FOLLOW, tmp_path / "follow", ignore=shutil.ignore_patterns("__pycache__"))


def test_the_follow_code_lists_exactly_the_modules_it_imports(tmp_path: pathlib.Path) -> None:
    modules = module_map.read_modules(SRC)
    follow = next(module for module in modules if module.name == NAME)
    assert follow.folder == FOLLOW
    assert follow.uses, "the follow code's module.toml lists no uses"
    assert undeclared_imports(FOLLOW, modules) == []
    assert unused_uses(follow) == [], "listed under uses, but no file of the follow code imports it"

    declared = _sample(tmp_path) / DECLARED_USES
    declared.write_text(
        declared.read_text().replace("uses = [\n", 'uses = [\n    "dev_org.core.board.loop.limits",\n')
    )
    assert unused_uses(module_map.read_module(declared)) == ["dev_org.core.board.loop.limits"]


def test_an_unlisted_import_from_the_follow_code_is_refused(tmp_path: pathlib.Path) -> None:
    sample = _sample(tmp_path)
    (sample / "stray.py").write_text("from dev_org.core.board.loop.limits import Limits\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        "dev_org.service.journal.follow (stray.py) imports dev_org.core.board.loop.limits.Limits, which it does not declare",
    ]


TESTS = SRC.parent.parent / "tests"
# Ways a test took a module's whole block from the drawn page and compared it.
WHOLE_BLOCK = (
    re.compile(r"block\(PAGE\.read_text\(\)\) =="),
    re.compile(r"\bblock in .*module-map\.md"),
)


def whole_block_checks(source: str) -> list[str]:
    """The lines of a test file that compare a whole module block of the drawn page."""
    return [line.strip() for line in source.splitlines() if any(form.search(line) for form in WHOLE_BLOCK)]


def test_no_test_compares_a_whole_block_of_the_drawn_page() -> None:
    # This file is left out: its own samples below have the refused form.
    others = sorted(set(TESTS.glob("test_*.py")) - {TESTS / "test_follow_module_uses.py"})
    found = {path.name: whole_block_checks(path.read_text()) for path in others}
    assert {name: lines for name, lines in found.items() if lines} == {}
    assert whole_block_checks("assert printed_block(PAGE.read_text()) == printed\n")
    assert whole_block_checks('assert block in (ROOT / "module-map.md").read_text()\n')
    assert not whole_block_checks("assert printed_block(PAGE.read_text())[0] == NAME\n")


def names_the_follow_module(page: str) -> bool:
    """Whether the drawn module page has a line for the follow module.

    Only the name is held: main redraws the uses under it, never a delivery (issue #4315).
    """
    return NAME in page.splitlines()


def test_the_follow_module_is_printed_and_shown_in_the_design_note(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["modules"]) == 0
    printed = printed_block(capsys.readouterr().out)
    assert "  -> dev_org.core.observe.views.views [views@1]" in printed
    page = PAGE.read_text()
    assert names_the_follow_module(page)
    # A page drawn before the follow code gained its last use still passes.
    lines = page.splitlines()
    last_use = lines.index(NAME) + len(printed) - 1
    assert names_the_follow_module("\n".join(lines[:last_use] + lines[last_use + 1 :]))
    assert not names_the_follow_module("dev_org\n  -> dev_org.service.journal.follow [module]\n")
