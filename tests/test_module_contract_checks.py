"""What the module checks say about each broken contract, word for word (issue #2813)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.agents.quality_python import complexity
from dev_org.commands import modules as module_map
from dev_org.commands.modules import Contract, Module, parse_use

_ENGINE = Contract("engine", 1, "protocol", ("dev_org.agents.protocol",), "contracts/engine.md")


def _agents(folder: Path, *, written_down: bool = True) -> Module:
    """A module that provides ``engine@1``, with the contract's file in place or not."""
    if written_down:
        (folder / "contracts").mkdir()
        (folder / _ENGINE.file).write_text("# engine\n", encoding="utf-8")
    return Module("dev_org.agents", folder, (_ENGINE,), None)


def _user(folder: Path, *uses: str, name: str = "dev_org.tui") -> Module:
    """A module that provides nothing and declares ``uses``."""
    return Module(name, folder, (), tuple(parse_use(text) for text in uses))


def test_a_contract_whose_file_is_missing_is_named(tmp_path: Path) -> None:
    assert module_map.contract_problems([_agents(tmp_path, written_down=False)]) == [
        "dev_org.agents provides engine@1, but contracts/engine.md is missing"
    ]


def test_a_use_of_a_contract_nobody_provides_is_named(tmp_path: Path) -> None:
    """The module may be unknown, or known without offering that contract."""
    user = _user(tmp_path, "dev_org.gateway:board@1", "dev_org.agents:quality@1")
    assert module_map.contract_problems([_agents(tmp_path), user]) == [
        "dev_org.tui uses dev_org.gateway:board@1, which is not provided",
        "dev_org.tui uses dev_org.agents:quality@1, which is not provided",
    ]


def test_a_use_of_the_wrong_version_is_named(tmp_path: Path) -> None:
    user = _user(tmp_path, "dev_org.agents:engine@2")
    assert module_map.contract_problems([_agents(tmp_path), user]) == [
        "dev_org.tui uses dev_org.agents:engine@2, which is not provided"
    ]


def test_provided_contracts_and_whole_modules_are_no_problem(tmp_path: Path) -> None:
    """A use of a whole module names no contract, so there is none to look for."""
    user = _user(tmp_path, "dev_org.agents:engine@1", "dev_org.cli_view")
    assert module_map.contract_problems([_agents(tmp_path), user]) == []


def test_missing_files_are_listed_before_wrong_uses(tmp_path: Path) -> None:
    modules = [_user(tmp_path, "dev_org.agents:engine@2"), _agents(tmp_path, written_down=False)]
    assert module_map.contract_problems(modules) == [
        "dev_org.agents provides engine@1, but contracts/engine.md is missing",
        "dev_org.tui uses dev_org.agents:engine@2, which is not provided",
    ]


def test_an_import_the_owning_module_does_not_provide_is_named(tmp_path: Path) -> None:
    """Only the inside of a providing module is refused, in alphabetical order."""
    user = _user(tmp_path)
    targets = {
        "dev_org.agents.secret",
        "dev_org.agents.acp",
        "dev_org.agents.protocol.Engine",
        "dev_org.cli_view",
        "dev_org.tui.screen",
    }
    assert module_map.unprovided(user, targets, [_agents(tmp_path), user]) == [
        "dev_org.tui imports dev_org.agents.acp, which dev_org.agents does not provide",
        "dev_org.tui imports dev_org.agents.secret, which dev_org.agents does not provide",
    ]


def test_the_innermost_module_owns_an_import(tmp_path: Path) -> None:
    """A providing module inside another one answers for its own names."""
    inner_contract = Contract("wire", 1, "protocol", ("dev_org.agents.acp.wire",), "contracts/wire.md")
    inner = Module("dev_org.agents.acp", tmp_path, (inner_contract,), None)
    user = _user(tmp_path)
    targets = {"dev_org.agents.acp.wire", "dev_org.agents.acp.client"}
    assert module_map.unprovided(user, targets, [_agents(tmp_path), inner, user]) == [
        "dev_org.tui imports dev_org.agents.acp.client, which dev_org.agents.acp does not provide"
    ]


def test_a_module_around_a_provider_may_import_its_own_inside(tmp_path: Path) -> None:
    """Everything below a module is its own, even where another module provides it."""
    around = _user(tmp_path, name="dev_org")
    assert module_map.unprovided(around, {"dev_org.agents.secret"}, [_agents(tmp_path), around]) == []


def test_a_module_inside_the_providers_folder_may_use_its_helpers(tmp_path: Path) -> None:
    """The same import is refused for a module outside that folder."""
    agents = _agents(tmp_path)
    inside = _user(tmp_path, name="dev_org.agents.acp")
    outside = _user(tmp_path, name="dev_org.agents_extra")
    modules = [agents, inside, outside]
    helper = {"dev_org.agents.helpers"}
    assert module_map.unprovided(inside, helper, modules) == []
    assert module_map.unprovided(outside, helper, modules) == [
        "dev_org.agents_extra imports dev_org.agents.helpers, which dev_org.agents does not provide"
    ]


def test_no_function_checking_the_contracts_is_over_complexity_ten() -> None:
    """Counted the way the quality report counts, which is stricter than the linter."""
    tree = ast.parse(Path(module_map.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"contract_problems", "unprovided"} <= set(found)
    assert {name: score for name, score in found.items() if score > 10} == {}
