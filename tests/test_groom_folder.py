"""Issue #3858: the groom and refill moved into one folder in the engine adapters.

The proposer, the grooming rules and the refill source used to sit at the top
of the engine adapters' module, each a separate job. They now live in their own
``groom`` folder, and the old top-level names only re-export them, so every
importer and patch keeps working.
"""

from __future__ import annotations

import ast
import importlib
import pathlib
from typing import TYPE_CHECKING

from dev_org.agents.groom import proposer, refill, rules
from dev_org.agents.groom.proposer import GroomProposer, claude_print
from dev_org.agents.groom.refill import RefillSource, RefillStep
from dev_org.agents.groom.rules import grooming_section
from dev_org.agents.groom_proposer import GroomProposer as OldProposer
from dev_org.agents.groom_proposer import claude_print as old_print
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


def test_the_groom_names_live_in_the_new_folder() -> None:
    """Criterion 1: the proposer, rules and refill source now sit in ``groom/``."""
    assert GroomProposer.__module__ == "dev_org.agents.groom.proposer"
    assert grooming_section.__module__ == "dev_org.agents.groom.rules"
    assert RefillSource.__module__ == "dev_org.agents.groom.refill"
    assert RefillStep.__module__ == "dev_org.agents.groom.refill"


def test_the_loop_wiring_and_engine_facts_import_the_new_folder() -> None:
    """Criterion 1: the two callers read the new addresses, not the old top-level ones."""
    wiring = _imports("src/dev_org/loop_wiring/refill_step.py")
    assert "dev_org.agents.groom.refill" in wiring
    assert "dev_org.agents.groom" in wiring  # its proposer, whose ``claude_print`` asks the engine
    assert not {"dev_org.agents", "dev_org.agents.refill_source"} & set(wiring)
    facts = _imports("src/dev_org/engine_facts.py")
    assert "dev_org.agents.groom.proposer" in facts
    assert "dev_org.agents.groom_proposer" not in facts


def test_the_old_addresses_are_the_same_names() -> None:
    """Criterion 2: the old modules re-export, so a caller gets the same objects."""
    assert OldProposer is GroomProposer
    assert old_print is claude_print
    assert OldSource is RefillSource


def test_a_patch_at_an_old_address_reaches_the_running_code(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 2: the old address is the moved module itself, so old patches still act."""
    assert importlib.import_module("dev_org.agents.groom_proposer") is proposer
    assert importlib.import_module("dev_org.agents.groom_rules") is rules
    assert importlib.import_module("dev_org.agents.refill_source") is refill
    monkeypatch.setattr("dev_org.agents.refill_source.on_main", lambda _path: False)
    assert refill.on_main("README.md") is False


def test_the_moved_proposer_still_leaves_the_split_core_alone() -> None:
    """The older import check reads the old file, so this one reads the file that holds the code."""
    names = _imports("src/dev_org/agents/groom/proposer.py")
    assert [name for name in names if name.startswith("dev_org.core.split")] == []


def test_no_groom_job_is_left_at_the_top_of_the_agents_folder() -> None:
    """Criterion 3: an old address holds no code, and is grouped only with the folder it points to."""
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
