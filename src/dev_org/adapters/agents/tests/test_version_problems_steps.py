"""A changed contract is held to two rules, each worded and ordered as before (issue #2913).

A contract is the part of a module that others rely on. Changing its file
needs a raised version, and a raised major version needs every consumer moved
off the old one.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.plan.modules import contracts
from dev_org.core.plan.modules.contracts import Declared, Provided, version_problems

ENGINE_FILE = "shop/engine/contracts/engine.md"
STORE_FILE = "shop/store/contracts/store.md"


def _provider(name: str, version: int, minor: int = 0) -> Declared:
    """A module of the shop that provides one contract, named like the module."""
    contract = Provided(name, version, minor, f"contracts/{name}.md")
    return Declared(f"shop.{name}", f"shop/{name}", (contract,), ())


def _consumer(name: str, *uses: tuple[str, str, int]) -> Declared:
    """A module of the shop that only uses contracts."""
    return Declared(f"shop.{name}", f"shop/{name}", (), uses)


def test_both_rules_refuse_in_module_order_with_their_exact_words() -> None:
    """The unraised contract comes first, then each consumer left on the old major version."""
    old_store = ("shop.store", "store", 1)
    consumers = [
        _consumer("view", ("shop.engine", "engine", 1), old_store),
        _consumer("moved", ("shop.store", "store", 2)),
        _consumer("admin", old_store),
    ]
    before = [_provider("engine", 1, 3), _provider("store", 1), *consumers]
    after = [_provider("engine", 1, 3), _provider("store", 2), *consumers]

    # The changed paths come in the other order: the modules decide the order, not the paths.
    assert version_problems([STORE_FILE, ENGINE_FILE], before, after) == [
        "shop.engine changed shop/engine/contracts/engine.md without raising engine above 1.3",
        "shop.view still uses shop.store:store@1, so store@2 would break it",
        "shop.admin still uses shop.store:store@1, so store@2 would break it",
    ]


def test_a_new_contract_and_a_raised_minor_version_are_accepted() -> None:
    """A new contract has no older version to pass, and a minor version breaks no consumer."""
    view = _consumer("view", ("shop.engine", "engine", 1), ("shop.store", "store", 1))
    before = [_provider("engine", 1), view]

    # The store is new, and at major version 2 while a consumer names 1: still not refused.
    assert version_problems([STORE_FILE], before, [_provider("engine", 1), _provider("store", 2), view]) == []
    assert version_problems([ENGINE_FILE], before, [_provider("engine", 1, 1), view]) == []


def test_no_function_of_the_contract_checks_is_over_complexity_ten() -> None:
    """Each version rule is a function of its own, and none in the module is tangled."""
    tree = ast.parse(pathlib.Path(contracts.__file__).read_text(encoding="utf-8"))
    counts = {n.name: complexity(n) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}

    assert {"_unraised_version", "_left_behind"} <= counts.keys()
    assert {name: count for name, count in counts.items() if count > 10} == {}
