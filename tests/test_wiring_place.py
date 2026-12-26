"""An issue may not ask for a new wiring file under the commands (issue #3766).

Issue #3692 asked for ``commands/session_wiring.py``, which the guard on
adapter imports in command files refuses, and two attempts failed on it.
``dev-org issue-check`` now refuses such an issue, and the groomer's rules
say where the file belongs instead.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

from dev_org.agents.groom_rules import grooming_section, with_rules
from dev_org.commands.issue_check import issue_check
from dev_org.core.backlog_refill import Candidate, DraftMend
from dev_org.core.slice_parser import parse_body, parse_issue
from dev_org.core.wiring_place import EXISTING_COMMAND_WIRING, WIRING_WORDS, misplaced_wiring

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
