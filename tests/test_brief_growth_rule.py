"""Every engine is told a source file may not grow (t-GH-1064)."""

from __future__ import annotations

from dev_org.agents.acp_adapter import AcpAdapter
from dev_org.agents.brief import GROWTH_RULE, MECHANICAL_FAULTS_RULE, RATCHET_TEST
from dev_org.agents.claude_code import ClaudeCodeAdapter


def test_the_rule_says_no_growth_and_a_new_module() -> None:
    assert "may not grow" in GROWTH_RULE
    assert "800 lines" in GROWTH_RULE
    assert "new small module" in GROWTH_RULE


def test_the_rule_names_the_ratchet_test() -> None:
    assert RATCHET_TEST in GROWTH_RULE


def test_both_engines_carry_the_rule() -> None:
    assert GROWTH_RULE in MECHANICAL_FAULTS_RULE
    claude = ClaudeCodeAdapter(client_factory=lambda _options: None).delivery_directive()
    assert GROWTH_RULE in claude
    acp = AcpAdapter(command="fake-acp", version="test").delivery_directive()
    assert GROWTH_RULE in acp
