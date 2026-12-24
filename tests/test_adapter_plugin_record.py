"""The record on how adapters plug in states the agreed rules (issue #3325, ADR-DEV-044)."""

from __future__ import annotations

import pathlib

RECORD = (
    pathlib.Path(__file__).resolve().parents[1]
    / "decisions"
    / "ADR-DEV-044-adapters-plug-in-through-the-core-contracts.md"
)


def _decision() -> str:
    text = RECORD.read_text(encoding="utf-8")
    return " ".join(text.split("\n## Decision\n", 1)[1].split("\n## ", 1)[0].split())


def test_the_record_states_the_built_in_and_plugin_rules_with_their_security() -> None:
    decision = _decision()
    assert "Built-in adapters are wired explicitly, in one place, when dev-org starts." in decision
    assert "load as plugins through the same contracts, as Python entry points" in decision
    assert "The core treats a built-in adapter and a plugin alike" in decision
    assert "A plugin runs with dev-org's rights." in decision
    assert "only plugins switched on in the settings load" in decision
    assert "dev-org shows which plugins are loaded" in decision
    assert "missing or do not fit their contract" in decision
