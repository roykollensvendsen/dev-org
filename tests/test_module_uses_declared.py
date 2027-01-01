"""A new module cannot leave its uses undeclared (issue #2331, epic #1026, epic #1608).

Before, ``dev-org modules`` printed ``uses (not yet declared)`` for three modules,
and nothing stopped a fourth from joining them. The modules already in that
state on main are named below; each has its own slice under epic #1026.

The list only shrinks: a module that declares its uses must leave it, and a
name not among those first recorded can never be put on it.

Run ``uv run python -m tests.test_module_uses_declared <module>`` to print
every dev_org name a module's code imports, the lines its ``uses`` list needs.
"""

from __future__ import annotations

import sys

from tests import _layer_folders as layer_folders
from tests.test_architecture import SRC, _dev_org_targets, undeclared_imports

from dev_org.entries.commands import modules as module_map

#: The modules without declared uses when issue #2331 was opened (21 Dec 2026).
#: Never add a name: a module leaves this list once its uses are declared.
FIRST_RECORDED = frozenset(
    {"dev_org.adapters.agents", "dev_org.adapters.gateway", "dev_org.adapters.gateway.board_read"}
)

#: The domain folders the layer-folder move made without uses (ADR-DEV-047, 1 Jan 2027):
#: listing them would switch on an import check their code never had. Never add a name.
#: Emptied by issue #6677: board, delivery, hosts and journal now declare their uses.
MOVE_RECORDED: frozenset[str] = frozenset()

#: The modules still allowed to leave their uses undeclared. Only ever shrinks.
#: Emptied by issue #2413, which declared the gateway's uses; the move's four domains joined it,
#: and issue #6677 declared theirs.
NOT_YET_DECLARED: frozenset[str] = MOVE_RECORDED

#: The command that prints a module's imports; ``{name}`` is the module.
IMPORTS_COMMAND = "uv run python -m tests.test_module_uses_declared {name}"


def undeclared_modules(modules: list[module_map.Module]) -> list[str]:
    """The name of each module whose ``module.toml`` declares no ``uses``."""
    return [module.name for module in modules if module.uses is None]


def unlisted_problems(modules: list[module_map.Module], allowed: frozenset[str]) -> list[str]:
    """A line for each module with no declared uses that the list does not allow."""
    return [
        f"{name} has a module.toml but declares no uses: list what it imports "
        f"(`{IMPORTS_COMMAND.format(name=name)}`) under uses in its module.toml"
        for name in undeclared_modules(modules)
        if name not in allowed
    ]


def stale_entries(modules: list[module_map.Module], allowed: frozenset[str]) -> list[str]:
    """A line for each listed name that now declares its uses, or that names no module."""
    undeclared = set(undeclared_modules(modules))
    return [
        f"{name} is on NOT_YET_DECLARED but declares its uses or is gone: remove it from the list"
        for name in sorted(allowed - undeclared)
    ]


def readded_entries(allowed: frozenset[str]) -> list[str]:
    """A line for each listed name that was not among the modules first recorded."""
    return [
        f"{name} was not on the list when issue #2331 or the folder move recorded it, so it may not be added"
        for name in sorted(allowed - FIRST_RECORDED - MOVE_RECORDED)
    ]


def imported_names(name: str, modules: list[module_map.Module]) -> list[str]:
    """Every dev_org name the code of module ``name`` imports, outside the module itself and its tests."""
    folder = next(module.folder for module in modules if module.name == name)
    code = [path for path in sorted(folder.rglob("*.py")) if "tests" not in path.relative_to(folder).parts]
    targets: set[str] = set()
    for path in code:
        targets |= _dev_org_targets(path)
    return sorted(target for target in targets if not module_map.within(target, name))


def test_every_module_without_declared_uses_is_on_the_list() -> None:
    problems = unlisted_problems(module_map.read_modules(SRC), NOT_YET_DECLARED)
    assert not problems, "\n".join(problems)


def test_a_module_that_declares_its_uses_leaves_the_list() -> None:
    problems = stale_entries(module_map.read_modules(SRC), NOT_YET_DECLARED)
    assert not problems, "\n".join(problems)


def test_the_list_never_gains_a_name() -> None:
    problems = readded_entries(NOT_YET_DECLARED)
    assert not problems, "\n".join(problems)


def _sample(name: str, *, uses: tuple[module_map.Use, ...] | None) -> module_map.Module:
    return module_map.Module(name=name, folder=SRC, provides=(), uses=uses)


def test_a_new_module_without_uses_is_refused_by_name_and_told_the_command() -> None:
    modules = [_sample("dev_org.adapters.gateway", uses=None), _sample("dev_org.newcomer", uses=None)]
    problems = unlisted_problems(modules, frozenset({"dev_org.adapters.gateway"}))
    assert len(problems) == 1
    assert "dev_org.newcomer" in problems[0]
    assert IMPORTS_COMMAND.format(name="dev_org.newcomer") in problems[0]


def test_a_module_whose_uses_are_declared_cannot_stay_on_the_list() -> None:
    modules = [_sample("dev_org.adapters.agents", uses=()), _sample("dev_org.adapters.gateway", uses=None)]
    problems = stale_entries(modules, frozenset({"dev_org.adapters.agents", "dev_org.adapters.gateway"}))
    assert problems == [
        "dev_org.adapters.agents is on NOT_YET_DECLARED but declares its uses or is gone: remove it from the list",
    ]


def test_a_name_removed_from_the_list_cannot_be_added_back() -> None:
    shrunk = FIRST_RECORDED - {"dev_org.adapters.gateway.board_read"}
    modules = [_sample(name, uses=None) for name in sorted(shrunk)] + [
        _sample("dev_org.adapters.gateway.board_read", uses=None),
    ]
    assert len(unlisted_problems(modules, shrunk)) == 1
    assert readded_entries(shrunk | {"dev_org.newcomer"}) != []


def test_the_imports_command_prints_what_a_module_imports() -> None:
    names = imported_names("dev_org.adapters.gateway.board_read", module_map.read_modules(SRC))
    assert names, "the board reader imports some dev_org name"
    assert not any(module_map.within(name, "dev_org.adapters.gateway.board_read") for name in names)


def test_the_board_reads_reach_the_gateway_only_through_its_contract() -> None:
    # Issue #2338: the loop's board reads list their uses, and the local board
    # and the dependency reads come only through the gateway contract's names.
    modules = module_map.read_modules(SRC)
    board_read = next(module for module in modules if module.name == "dev_org.adapters.gateway.board_read")
    assert board_read.uses is not None
    assert [use.label for use in board_read.uses if use.module == "dev_org.adapters.gateway"] == ["gateway@1"]
    assert undeclared_imports(board_read.folder, modules) == []


SERVICE_DOMAINS = ("board", "delivery", "hosts", "journal")


def unprovided_keys(modules: list[module_map.Module]) -> set[str]:
    """The ``importer -> owner.part`` key of every contract refusal in a module that declares its uses."""
    lines = [
        line for module in modules if module.uses is not None for line in undeclared_imports(module.folder)
    ]
    return {key for line in lines if (key := layer_folders.unprovided_key(line))}


def test_the_four_service_domains_declare_their_uses_and_keep_to_them() -> None:
    # Issue #6677: board, delivery, hosts and journal list their uses, so the
    # import check reads their code, and every refusal left is one a list names.
    modules = module_map.read_modules(SRC)
    for domain in SERVICE_DOMAINS:
        module = next(module for module in modules if module.name == f"dev_org.service.{domain}")
        assert module.uses, f"{module.name} declares no uses"
        refused = [
            line
            for line in undeclared_imports(module.folder, modules)
            if not layer_folders.excused(SRC, line)
        ]
        assert refused == [], "\n".join(refused)


def test_every_allowed_unprovided_import_is_still_made() -> None:
    stale = sorted(set(layer_folders.UNPROVIDED_ALLOWED) - unprovided_keys(module_map.read_modules(SRC)))
    assert not stale, f"gone now; drop them from UNPROVIDED_ALLOWED: {stale}"


def test_a_refusal_of_an_unprovided_name_reads_as_its_owner_and_first_part() -> None:
    line = "dev_org.service.x imports dev_org.adapters.agents.registry.lookup, which dev_org.adapters.agents does not provide (a.py)"
    assert layer_folders.unprovided_key(line) == "dev_org.service.x -> dev_org.adapters.agents.registry"
    assert (
        layer_folders.unprovided_key("dev_org.a (b.py) imports dev_org.c, which it does not declare") is None
    )


def main(argv: list[str]) -> int:
    """Print each dev_org name the named module imports, one per line."""
    if len(argv) != 1:
        sys.stderr.write(f"usage: {IMPORTS_COMMAND.format(name='<module>')}\n")
        return 2
    sys.stdout.writelines(f"{name}\n" for name in imported_names(argv[0], module_map.read_modules(SRC)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
