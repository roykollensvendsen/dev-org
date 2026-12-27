"""Every branch shape dev-org makes names its issue, a diagnosis fix too (issue #5277).

On 27 December a flow diagnosis's fix branch ``devorg/diagnosis-5159-...`` was
read as the issue ``diagnosis``: the watch asked GitHub for ``issues/diagnosis``
six times, and the conflict step handed PR #5270 to a person although PR #5265
had already delivered issue #5159.
"""

from __future__ import annotations

import pytest

from dev_org.core.branches import is_diagnosis_branch, issue_number_from_branch
from dev_org.gateway.board_read.reads import branch_issue_number

_SHAPES = [
    ("devorg/5159-a-diagnosis-branch", "5159"),
    ("devorg-t-GH-5159-fix", "5159"),
    ("devorg/diagnosis-5159-tag-collision", "5159"),
    ("devorg/diagnosis-5159", "5159"),
    ("fix/5159-decimals", None),
    ("main", None),
    ("devorg/diagnosis-cause-only", None),
    ("", None),
]


@pytest.mark.parametrize(("branch", "issue"), _SHAPES)
def test_each_branch_shape_names_its_issue(branch: str, issue: str | None) -> None:
    assert issue_number_from_branch(branch) == issue
    assert branch_issue_number(branch) == (issue or "")


def test_only_a_diagnosis_branch_with_a_number_is_a_diagnosis_branch() -> None:
    assert is_diagnosis_branch("devorg/diagnosis-5159-tag-collision")
    assert not is_diagnosis_branch("devorg/diagnosis-cause-only")
    assert not is_diagnosis_branch("devorg/5159-a-diagnosis-branch")
