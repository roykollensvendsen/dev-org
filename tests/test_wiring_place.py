"""An issue may not ask for a new wiring file under the commands (issue #3766).

Issue #3692 asked for ``commands/session_wiring.py``, which the guard on
adapter imports in command files refuses, and two attempts failed on it.
``dev-org issue-check`` now refuses such an issue, and the groomer's rules
say where the file belongs instead.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import pytest

from dev_org.agents.groom_proposer import GroomProposer
from dev_org.agents.groom_rules import grooming_section, with_rules
from dev_org.commands.issue_check import issue_check
from dev_org.core.backlog_groom import GroomNeed, GroomRefusedError
from dev_org.core.backlog_refill import Candidate, DraftMend
from dev_org.core.board import BoardIssue
from dev_org.core.slice_parser import parse_body, parse_issue
from dev_org.core.wiring_place import EXISTING_COMMAND_WIRING, WIRING_WORDS, misplaced_wiring
from dev_org.loop_wiring.groom_split import SPLIT_STEPS

ROOT = Path(__file__).resolve().parents[1]
_COMMANDS_FILE = "src/dev_org/commands/session_wiring.py"


def _body(path: str) -> str:
    return "\n".join(
        [
            "## Why",
            "",
            "The session loop needs its adapters picked in one place.",
            "",
            "## Acceptance criteria",
            "",
            "- [ ] 1. The loop picks its adapters in one file.",
            "- [ ] 2. A test shows it.",
            "",
            "## Expected files",
            "",
            f"- {path}",
            "",
            "## Depends on",
            "",
            "- nothing",
            "",
        ]
    )


def _check(tmp_path: Path, path: str) -> int:
    body = tmp_path / "body.md"
    body.write_text(_body(path), encoding="utf-8")
    args = argparse.Namespace(repo="o/r", path=str(body), scan_all=False, json=False, issue="")
    return issue_check(args)


def test_issue_check_refuses_a_new_wiring_file_under_commands(tmp_path, capsys):
    assert _check(tmp_path, "src/dev_org/commands/session_wiring.py") == 1
    out = capsys.readouterr().out
    assert "src/dev_org/loop_wiring/" in out
    assert WIRING_WORDS in out


def test_issue_check_accepts_the_same_file_under_loop_wiring(tmp_path, capsys):
    assert _check(tmp_path, "src/dev_org/loop_wiring/session_wiring.py") == 0
    assert "follows the grammar" in capsys.readouterr().out


def test_the_fault_comes_from_the_body_grammar():
    faults = parse_body(_body("`src/dev_org/commands/session_wiring.py`")).faults
    assert [fault.code for fault in faults] == ["misplaced_wiring"]


def test_a_labelled_issue_on_the_board_is_refused_only_for_commands_wiring():
    labels = ("type:delivery", "prio:2", "ready")
    refused = parse_issue(_body(_COMMANDS_FILE), title="Pick adapters in one place", labels=labels)
    accepted = parse_issue(
        _body("src/dev_org/loop_wiring/session_wiring.py"), title="Pick adapters in one place", labels=labels
    )
    assert [(fault.code, fault.words) for fault in refused.faults] == [("misplaced_wiring", WIRING_WORDS)]
    assert accepted.is_slice


def test_a_wiring_file_in_a_folder_below_the_commands_is_refused_too():
    assert misplaced_wiring("src/dev_org/commands/session/refill_wiring.py")
    assert misplaced_wiring("src/dev_org/commands/session_wiring/__init__.py")


def test_an_existing_command_wiring_file_may_still_be_changed():
    assert not misplaced_wiring("src/dev_org/commands/refill_wiring.py")
    assert not misplaced_wiring("src/dev_org/commands/issue_check.py")


def test_the_list_of_existing_command_wiring_files_names_only_real_files():
    on_disk = {path.name for path in (ROOT / "src/dev_org/commands").glob("*wiring*.py")}
    assert on_disk >= EXISTING_COMMAND_WIRING


def test_no_wiring_file_joins_the_commands_folder_unlisted():
    on_disk = {path.name for path in (ROOT / "src/dev_org/commands").rglob("*wiring*.py")}
    assert on_disk <= EXISTING_COMMAND_WIRING, "new wiring belongs in src/dev_org/loop_wiring/"


def test_a_drafted_issue_naming_commands_wiring_is_sent_back_and_redrafted():
    sent_back: list[str] = []

    def redraft(draft: Candidate, fault: str) -> Candidate:
        sent_back.append(fault)
        return replace(draft, body=_body("src/dev_org/loop_wiring/session_wiring.py"))

    first = Candidate("GH-1", "Pick the session loop's adapters in one place", _body(_COMMANDS_FILE))
    filed, unready, fault = DraftMend(redraft=redraft).judge(first, ())
    assert sent_back == [fault]
    assert WIRING_WORDS in fault
    assert unready == []
    assert "src/dev_org/loop_wiring/session_wiring.py" in filed.body


def test_the_groomers_brief_tells_the_engine_where_wiring_belongs():
    brief = with_rules("Propose one issue.", ROOT / "skills/dev-org-backlog/SKILL.md")
    assert "No new wiring file under `src/dev_org/commands/`" in brief
    assert "belongs in `src/dev_org/loop_wiring/`" in brief
    assert brief.endswith("Propose one issue.")


def test_the_groomers_rules_carry_the_same_rule():
    section = grooming_section(ROOT / "skills/dev-org-backlog/SKILL.md")
    assert "src/dev_org/commands/" in section
    assert "src/dev_org/loop_wiring/" in section


class _Board:
    """A stand-in board that keeps the comments the groomer posts."""

    def __init__(self) -> None:
        self.posted: list[str] = []

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return []

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.posted.append(body)


def _groom(answer: str, need: GroomNeed) -> list[str]:
    """What the groomer posts when its engine gives this answer."""
    board = _Board()
    GroomProposer(board, lambda _prompt: answer, split=SPLIT_STEPS)(need)
    return board.posted


def _files_need() -> GroomNeed:
    """An issue that only lacks its list of expected files."""
    body = _body(_COMMANDS_FILE).replace(f"## Expected files\n\n- {_COMMANDS_FILE}\n\n", "")
    return GroomNeed(BoardIssue("9", "Pick adapters in one place", body=body), "groom", ("Expected files",))


def _split_need() -> GroomNeed:
    """An issue with four criteria, which is one too many for one delivery."""
    more = "- [ ] 2. A test shows it.\n- [ ] 3. Three.\n- [ ] 4. Four."
    body = _body("src/dev_org/core/x.py").replace("- [ ] 2. A test shows it.", more)
    return GroomNeed(BoardIssue("9", "Pick adapters in one place", body=body), "split")


def _split_answer(path: str) -> str:
    parts = [
        {"part": 1, "criteria": [1, 2], "title": "First half", "expected_files": [path]},
        {"part": 2, "criteria": [3, 4], "title": "Second half", "expected_files": ["src/dev_org/core/x.py"]},
    ]
    return json.dumps({"issue": 9, "reason": "Too large.", "parts": parts})


def test_the_groomer_never_posts_a_file_list_with_commands_wiring():
    with pytest.raises(GroomRefusedError, match="loop_wiring"):
        _groom(f"## Expected files\n\n- {_COMMANDS_FILE}\n", _files_need())
    posted = _groom("## Expected files\n\n- src/dev_org/loop_wiring/session_wiring.py\n", _files_need())
    assert "src/dev_org/loop_wiring/session_wiring.py" in posted[0]


def test_the_groomer_never_posts_a_split_with_commands_wiring():
    with pytest.raises(GroomRefusedError, match=r"part 1: .*loop_wiring"):
        _groom(_split_answer(_COMMANDS_FILE), _split_need())
    posted = _groom(_split_answer("src/dev_org/loop_wiring/session_wiring.py"), _split_need())
    assert "src/dev_org/loop_wiring/session_wiring.py" in posted[0]
