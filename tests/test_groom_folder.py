"""Issue #3858: the groom and refill moved into one folder in the engine adapters.

The proposer, the grooming rules and the refill source used to sit at the top
of the engine adapters' module, each a separate job. They now live in their own
``groom`` folder, and the old top-level names only re-export them, so every
importer and patch keeps working.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.agents.groom.proposer import GroomProposer, claude_print
from dev_org.agents.groom.refill import RefillSource, RefillStep
from dev_org.agents.groom.rules import grooming_section
from dev_org.agents.groom_proposer import GroomProposer as OldProposer
from dev_org.agents.groom_proposer import claude_print as old_print
from dev_org.agents.refill_source import RefillSource as OldSource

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
    refill = _imports("src/dev_org/loop_wiring/refill_step.py")
    assert "dev_org.agents.groom.refill" in refill
    assert "dev_org.agents.refill_source" not in refill
    facts = _imports("src/dev_org/engine_facts.py")
    assert "dev_org.agents.groom.proposer" in facts
    assert "dev_org.agents.groom_proposer" not in facts


def test_the_old_addresses_are_the_same_names() -> None:
    """Criterion 2: the old modules re-export, so a caller gets the same objects."""
    assert OldProposer is GroomProposer
    assert old_print is claude_print
    assert OldSource is RefillSource
