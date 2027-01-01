"""Every engine is told a source file may not grow (t-GH-1064)."""

from __future__ import annotations

import pathlib

from dev_org.adapters.agents import brief
from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.brief import GROWTH_RULE, LAYER_RULE, MECHANICAL_FAULTS_RULE, RATCHET_TEST
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter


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


def test_both_engines_say_a_new_file_gets_a_line_in_its_folder_guide() -> None:
    """On 23 December PR #3206 (issue #3154) added a module its folder guide never named.

    The agents guide test went red in CI only; the brief never told the engine.
    """
    rule = brief.GUIDE_RULE
    assert "`AGENTS.md`" in rule
    assert '"What is here"' in rule
    assert "new Python file" in rule
    claude = ClaudeCodeAdapter(client_factory=lambda _options: None).delivery_directive()
    acp = AcpAdapter(command="fake-acp", version="test").delivery_directive()
    assert rule in MECHANICAL_FAULTS_RULE
    assert rule in claude
    assert rule in acp


def test_the_brief_names_every_ratchet_test_in_the_repository() -> None:
    """On 20 December PR #2104 (issue #2097) went red on the quality ratchet the brief never named.

    The engine ran the one ratchet its brief told it to and pushed four new
    upward imports; only CI ran ``src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet.py``.
    """
    tests = pathlib.Path(__file__).resolve().parents[5] / "tests"
    ratchets = sorted(f"tests/{path.name}" for path in tests.glob("test_*ratchet*.py"))
    assert ratchets, "no ratchet test found next to this test"
    missing = [name for name in ratchets if name not in MECHANICAL_FAULTS_RULE]
    assert not missing, f"the engine brief never names {missing}"


def test_the_rule_says_a_lower_layer_may_not_import_a_higher_one() -> None:
    assert "higher layer" in LAYER_RULE
    assert LAYER_RULE in MECHANICAL_FAULTS_RULE


def test_the_brief_says_the_quality_ratchet_counts_complexity_stricter_than_ruff() -> None:
    """On 20 December PR #2117 (issue #1700) passed ruff and went red on 22 -> 24 complex functions.

    Ruff's C901 counts neither ``and``/``or``, ``assert``, a conditional
    expression nor a comprehension, which the quality ratchet counts; the new
    grid function scored 19 there and passed ruff. The brief must say so.
    """
    rule = getattr(brief, "COMPLEXITY_RULE", "")
    assert "complexity 10" in rule
    assert "ruff" in rule
    for counted in ("`and`", "`assert`", "comprehension"):
        assert counted in rule
    assert brief.QUALITY_RATCHET_TEST in rule
    assert rule in MECHANICAL_FAULTS_RULE
