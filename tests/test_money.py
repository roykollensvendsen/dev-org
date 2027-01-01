"""The money helpers live in a small module of their own (issue #5716).

The flow views add and print money; before, they imported the whole journal
package for it, and a change to the journal reached them.
"""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal

from dev_org.core.observe.log import log
from dev_org.core.observe.quality.quality.profile import CLEAN
from dev_org.model.results import money

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


def _dev_org_imports(path: pathlib.Path) -> set[str]:
    """Every dev_org module one source file imports."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    names |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return {name for name in names if name.startswith("dev_org")}


def test_the_money_module_imports_no_other_dev_org_module() -> None:
    assert _dev_org_imports(_SRC / "model" / "results" / "money.py") == set()


def test_the_journal_reuses_the_money_helpers() -> None:
    assert log.format_money is money.format_money
    assert log.sum_costs is money.sum_costs
    assert log.CostSum is money.CostSum


def test_the_flow_views_no_longer_import_the_journal() -> None:
    for path in sorted((_SRC / "core" / "observe" / "flow" / "flow").glob("*.py")):
        found = {name for name in _dev_org_imports(path) if name.split(".")[:3] == ["dev_org", "core", "log"]}
        assert found == set(), path.name


def test_the_money_module_sits_in_the_core_common_layer() -> None:
    assert CLEAN.layer_of("model.results.money") == "core-common"


def test_money_reads_the_same_as_before() -> None:
    payload = {
        "tokens_in": 1_000_000,
        "tokens_out": 0,
        "price_per_million_in": "0.1483",
        "price_per_million_out": 1,
    }
    cost = money.sum_costs([payload, {"tokens_in": 5}])
    assert cost.unknown == 1
    assert money.format_money(cost.totals) == "USD 0.15"
    assert money.format_money({"USD": Decimal("0.12"), "EUR": Decimal("0.05")}) == "EUR 0.05 and USD 0.12"
