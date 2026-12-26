"""Issue #3858: the groom and refill sit in one folder, one test per acceptance criterion.

Each test here pins one acceptance criterion from the delivery brief, so the
refactor is proven against the criteria themselves. The proposer, the grooming
rules and the refill source moved out of the engine adapters' top level into
their own ``groom`` folder, and the old top-level names re-export them.
"""

from __future__ import annotations

import ast
import importlib
import pathlib
from typing import TYPE_CHECKING

from dev_org.agents.groom import refill as groom_refill
from dev_org.agents.groom.proposer import GroomProposer
from dev_org.agents.groom.refill import RefillSource
from dev_org.agents.groom.rules import grooming_section
from dev_org.agents.groom_proposer import GroomProposer as OldProposer
from dev_org.agents.groom_rules import grooming_section as old_grooming_section
from dev_org.agents.quality_python import PythonAdapter
from dev_org.agents.refill_source import RefillSource as OldSource
from dev_org.core.quality.jobs import import_groups

if TYPE_CHECKING:
    import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _imports(rel: str) -> list[str]:
    """The dotted modules a source file imports from, for its given path."""
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]


def test_criterion_1_the_three_names_live_in_the_groom_folder() -> None:
    """Criterion 1: the proposer, rules and refill source live in ``groom/``."""
    assert GroomProposer.__module__ == "dev_org.agents.groom.proposer"
    assert grooming_section.__module__ == "dev_org.agents.groom.rules"
    assert RefillSource.__module__ == "dev_org.agents.groom.refill"


def test_criterion_1_the_callers_import_the_new_folder() -> None:
    """Criterion 1: the loop wiring and the engine facts read the new addresses."""
    wiring = _imports("src/dev_org/loop_wiring/refill_step.py")
    assert "dev_org.agents.groom.refill" in wiring
    assert "dev_org.agents.groom" in wiring
    assert not {"dev_org.agents", "dev_org.agents.refill_source"} & set(wiring)
    facts = _imports("src/dev_org/engine_facts.py")
    assert "dev_org.agents.groom.proposer" in facts
    assert "dev_org.agents.groom_proposer" not in facts


def test_criterion_2_the_old_addresses_re_export_the_same_names() -> None:
    """Criterion 2: the old modules re-export, so callers get the same objects."""
    assert OldProposer is GroomProposer
    assert OldSource is RefillSource
    assert old_grooming_section is grooming_section
    assert importlib.import_module("dev_org.agents.groom_proposer") is not None


def test_criterion_2_a_patch_at_an_old_address_reaches_the_running_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Criterion 2: the old address is the moved module, so old patches still act."""
    monkeypatch.setattr("dev_org.agents.refill_source.on_main", lambda _path: False)
    assert groom_refill.on_main("README.md") is False


def test_criterion_3_no_groom_job_is_left_at_the_agents_top_level() -> None:
    """Criterion 3: an old address holds no code, and is grouped only with its folder."""
    package = ROOT / "src" / "dev_org"
    adapter = PythonAdapter()
    facts = [adapter.read(package, path) for path in adapter.files(package) if "agents" in path.parts]
    old = {"agents/groom_proposer.py", "agents/groom_rules.py", "agents/refill_source.py"}
    assert [f.path for f in facts if f.path in old and (f.functions or f.classes)] == []
    groups = [set(group) for group in import_groups(facts) if old & set(group)]
    assert groups
    for group in groups:
        assert group - old
        assert all(name.startswith("agents/groom/") for name in group - old)
