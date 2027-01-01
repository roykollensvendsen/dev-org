"""A PR held for the likeness check is named as such in the merge message (issue #1341).

On 17 December the merge pass said "a PR the operator holds back with
needs:human is never armed" for PR #1337, which carried no label at all: it
only waited for a person to compare the terminal view with the demo. These
tests run one pass over the likeness gate's fake GitHub with one PR held for
the likeness check and one labelled ``needs:human``, and read the message.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.gate.merge_pass import hold_for_likeness
from dev_org.core.merge.steps.merge import HELD_BY_HAND, HELD_FOR_LIKENESS, MergeService, MergeState
from dev_org.core.merge.steps.merge.tests.test_likeness_gate import FakeGitHub

if TYPE_CHECKING:
    from pathlib import Path

VIEW_FILE = "src/dev_org/entries/tui/app.py"


def _message(github: FakeGitHub, tmp_path: Path) -> str:
    shaped = hold_for_likeness(github.list_open_prs(), github, None, tmp_path / "likeness.json")
    service = MergeService(gateway=github, state=MergeState(shadow_rounds=0))  # type: ignore[arg-type]
    return service.run_once(shaped).reason


def test_the_two_holds_are_named_apart_in_one_pass(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("1337", [VIEW_FILE])
    github.add("1338", ["src/dev_org/commands/needs.py"], labels=("needs:human",))

    message = _message(github, tmp_path)

    assert HELD_FOR_LIKENESS == "waits for a person to compare it with the demo (likeness:ok)"
    assert f"#1337 ({HELD_FOR_LIKENESS})" in message
    assert f"#1338 ({HELD_BY_HAND})" in message
    assert f"#1337 ({HELD_BY_HAND})" not in message
    assert github.calls == []


def test_a_view_pr_the_operator_also_holds_keeps_the_needs_human_message(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("1339", [VIEW_FILE], labels=("needs:human",))

    message = _message(github, tmp_path)

    assert HELD_BY_HAND in message
    assert HELD_FOR_LIKENESS not in message


def test_a_lone_needs_human_pr_keeps_todays_message(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("1340", ["src/dev_org/commands/needs.py"], labels=("needs:human",))

    assert HELD_BY_HAND == "a PR the operator holds back with needs:human is never armed"
    assert HELD_BY_HAND in _message(github, tmp_path)
