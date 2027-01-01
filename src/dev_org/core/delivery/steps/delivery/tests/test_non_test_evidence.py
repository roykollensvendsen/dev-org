"""A file or a sentence named as evidence gets its own verdict line (issue #2504).

On 17 December issue #1243 was released after three attempts: the engine
named a file, then a sentence, as a criterion's evidence, and dev-org read
each as a test that "was not found". The engine was never told what kind of
evidence a criterion needs.
"""

from __future__ import annotations

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
from dev_org.core.delivery.steps.delivery.evidence import BranchHead, criterion_evidence_lines

_ISSUE = """## Why

Text in the repository stays English.

## Acceptance criteria

- [ ] 1. A tracked file with a Norwegian letter fails the commit.
"""


def _no_git(*_args: str) -> str:
    return ""


def _line(named: str) -> str:
    """The evidence line the delivery writes when the report names ``named`` for criterion 1."""
    (evidence,) = criterion_evidence_lines(
        {"body": _ISSUE},
        report=EngineReport(criteria={"1": named}),
        verification={"results": [{"passed": True}]},
        junit={"test_something_else": "passed"},
        head=BranchHead(git=_no_git, name="devorg/1243", test_changed=lambda _test: True),
    )
    return evidence.evidence


def test_a_file_named_as_evidence_gets_its_own_line() -> None:
    line = _line("tests/test_english_only.py")
    assert line.startswith("Not met:")
    assert (
        "tests/test_english_only.py is a file, not a test: name the test function that proves the criterion"
    ) in line
    assert "was not found" not in line


def test_a_sentence_named_as_evidence_gets_its_own_line() -> None:
    line = _line("A new hook needs a caller in the running program")
    assert line.startswith("Not met:")
    assert "the evidence is a sentence, not a test" in line
    assert "was not found" not in line


def test_a_test_named_as_evidence_still_reads_as_a_test() -> None:
    line = _line("tests/test_english_only.py::test_a_norwegian_letter_fails")
    assert "test_a_norwegian_letter_fails" in line
    assert "is a file" not in line
    assert "sentence" not in line


def test_the_brief_says_evidence_is_one_test_function() -> None:
    claude = ClaudeCodeAdapter(client_factory=lambda _options: None).delivery_directive()
    acp = AcpAdapter(command="fake-acp", version="test").delivery_directive()
    for brief in (claude, acp):
        assert "evidence in the report is one test function, written `path::name`" in brief
