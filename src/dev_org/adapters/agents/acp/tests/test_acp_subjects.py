"""The engine's commit subjects are made to follow the commit rules (issue #1742).

The rule lives in ``dev_org.adapters.agents.acp.subjects`` as plain functions; the ACP
adapter only calls them.
"""

from __future__ import annotations

from dev_org.adapters.agents.acp import subjects
from dev_org.adapters.agents.acp.adapter import AcpAdapter


def test_a_subject_that_breaks_the_rules_is_rewritten_into_one_that_follows_them() -> None:
    """A lowercase, over-long subject comes back capitalized and within 72 characters."""
    broken = "fix: make the engine's subjects follow the rules " + "and keep going " * 4
    assert not subjects.subject_is_compliant(broken)
    fixed = subjects.normalize_subject(broken)
    assert subjects.subject_is_compliant(fixed)
    assert fixed.startswith("fix: Make the engine's subjects")
    assert len(fixed) <= subjects.SUBJECT_LIMIT


def test_rewrite_message_keeps_the_body_and_a_compliant_subject_as_they_are() -> None:
    """Only the first line changes, and a message that already passes is untouched."""
    message = "feat: lowercase start\n\nThe body stays exactly.\n"
    assert subjects.rewrite_message(message) == "feat: Lowercase start\n\nThe body stays exactly.\n"
    good = "feat: Already fine\n\nBody.\n"
    assert subjects.rewrite_message(good) == good


def test_the_adapter_no_longer_defines_the_subject_functions() -> None:
    """The subject job left the adapter class (slice A2 of the module map)."""
    for name in (
        "_subject_is_compliant",
        "_normalize_subject",
        "_rewrite_message",
        "_normalize_engine_subjects",
        "_subject_filter_script",
    ):
        assert not hasattr(AcpAdapter, name), name
