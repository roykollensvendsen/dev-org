"""Contract changes run their consumers' tests and raise their versions (issue #1463, MOD-R3, MOD-R4)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from _nested_run import plain_env

from dev_org.core.plan.modules.contracts import (
    CONTRACT_CHANGE_LABEL,
    ContractTest,
    Declared,
    consumer_tests,
    contract_change,
    declared,
    read_contract_tests,
    untested_uses,
    version_problems,
)
from dev_org.entries.commands import check
from dev_org.entries.commands.check import _gates

PROVIDER_TOML = """
[module]
name = "shop.engine"

[[module.provides]]
contract = "engine"
version = {version}
minor = {minor}
form = "protocol"
names = ["shop.engine.api"]
file = "contracts/engine.md"
"""

CONSUMER_TOML = """
[module]
name = "shop.view"
uses = ["shop.engine:engine@{version}"]
"""

CONSUMER_TEST = """
import pytest

from shop.engine.api import greet

pytestmark = pytest.mark.contract("shop.engine:engine@1")


def test_greet_names_the_person():
    assert greet("Ada") == "hello Ada"
"""


def _repo(root: Path, greeting: str) -> None:
    (root / "shop/engine/contracts").mkdir(parents=True, exist_ok=True)
    (root / "shop/view/tests").mkdir(parents=True, exist_ok=True)
    (root / "shop/__init__.py").write_text("")
    (root / "shop/engine/__init__.py").write_text("")
    (root / "shop/engine/api.py").write_text(f"def greet(name):\n    return f'{greeting} {{name}}'\n")
    (root / "shop/engine/contracts/engine.md").write_text("greet(name) says hello to name.\n")
    (root / "shop/view/tests/test_engine_contract.py").write_text(CONSUMER_TEST)
    (root / "conftest.py").write_text(
        "def pytest_configure(config):\n"
        "    config.addinivalue_line('markers', 'contract(name): a contract test')\n"
    )


def _modules(provider_version: int = 1, minor: int = 0, consumer_version: int = 1) -> list[Declared]:
    return [
        declared("shop/engine", PROVIDER_TOML.format(version=provider_version, minor=minor)),
        declared("shop/view", CONSUMER_TOML.format(version=consumer_version)),
    ]


def _run(root: Path, tests: list[str]) -> int:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly", *tests],
        cwd=root,
        env=plain_env(),
        capture_output=True,
        check=False,
    ).returncode


def test_a_provider_change_runs_the_consumer_contract_test_and_a_break_turns_it_red(tmp_path: Path) -> None:
    _repo(tmp_path, "hello")
    tests = read_contract_tests(tmp_path)
    assert [(t.path, t.provider, t.contract, t.version) for t in tests] == [
        ("shop/view/tests/test_engine_contract.py", "shop.engine", "engine", 1)
    ]
    selected = consumer_tests(["shop/engine/api.py"], _modules(), tests)
    assert selected == ["shop/view/tests/test_engine_contract.py"]
    assert _run(tmp_path, selected) == 0
    _repo(tmp_path, "hi")  # the provider breaks what the consumer relies on
    assert _run(tmp_path, consumer_tests(["shop/engine/api.py"], _modules(), tests)) != 0


def test_a_change_outside_any_provider_runs_no_contract_test(tmp_path: Path) -> None:
    _repo(tmp_path, "hello")
    assert consumer_tests(["shop/view/page.py", "README.md"], _modules(), read_contract_tests(tmp_path)) == []


def test_a_contract_file_changed_without_a_raised_version_is_refused() -> None:
    changed = ["shop/engine/contracts/engine.md"]
    problems = version_problems(changed, _modules(), _modules())
    assert problems == [
        "shop.engine changed shop/engine/contracts/engine.md without raising engine above 1.0"
    ]
    assert version_problems(changed, _modules(), _modules(minor=1)) == []


def test_a_raised_major_is_refused_while_a_consumer_names_the_old_one() -> None:
    changed = ["shop/engine/contracts/engine.md"]
    problems = version_problems(changed, _modules(), _modules(provider_version=2))
    assert problems == ["shop.view still uses shop.engine:engine@1, so engine@2 would break it"]
    assert version_problems(changed, _modules(), _modules(provider_version=2, consumer_version=2)) == []


def test_a_change_that_leaves_the_contract_file_alone_needs_no_new_version() -> None:
    assert version_problems(["shop/engine/api.py"], _modules(), _modules()) == []


def test_a_contract_change_is_labelled_and_names_every_consumer_with_its_tests(tmp_path: Path) -> None:
    _repo(tmp_path, "hello")
    lines = contract_change(
        ["shop/engine/contracts/engine.md"], _modules(minor=1), read_contract_tests(tmp_path)
    )
    text = "\n".join(lines)
    assert f"Label: `{CONTRACT_CHANGE_LABEL}`" in text
    assert "consumer `shop.view`: `shop/view/tests/test_engine_contract.py`" in text
    assert "Experts of both sides: `shop.engine`, `shop.view`" in text


def test_the_local_check_refuses_an_unraised_contract_against_the_base_ref() -> None:
    """``dev-org check`` carries the contract gate, and it passes on this branch against main."""
    root = Path(__file__).resolve().parent.parent
    assert check.CONTRACT_GATE in _gates()
    result = subprocess.run(
        ["bash", "-c", check.CONTRACT_GATE], cwd=root, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_aggregate_gate_turns_red_when_a_contract_test_fails() -> None:
    """Branch protection waits on the aggregate job, so it must wait on the contract job too."""
    workflow = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "checks.yml").read_text()
    gate = re.search(r"^  checks-final:\n(.*?)(?=^  [a-z][a-z-]*:\n|\Z)", workflow, re.MULTILINE | re.DOTALL)
    assert gate, "no aggregate job in the workflow"
    assert re.search(r"needs: \[[^\]]*\bcontracts\b", gate.group(1))
    assert "needs.contracts.result == 'failure'" in gate.group(1)
    assert "needs.contracts.result == 'cancelled'" in gate.group(1)


def test_a_change_without_a_contract_file_is_no_contract_change(tmp_path: Path) -> None:
    _repo(tmp_path, "hello")
    assert contract_change(["shop/engine/api.py"], _modules(), read_contract_tests(tmp_path)) == []


def test_a_use_counts_as_tested_only_by_a_marked_test_in_the_consumers_folder() -> None:
    view = declared("src/shop/view", CONSUMER_TOML.format(version=1))
    elsewhere = "src/shop/engine/tests/test_side.py"
    tests = [ContractTest(elsewhere, "shop.engine", "engine", 1)]
    assert [(module.name, use) for module, use in untested_uses([view], tests)] == [
        ("shop.view", "shop.engine:engine@1")
    ]
    tests.append(ContractTest("src/shop/view/tests/test_engine.py", "shop.engine", "engine", 1))
    assert untested_uses([view], tests) == []
