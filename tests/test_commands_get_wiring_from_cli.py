"""Three commands get the delivery wiring from the command line (issue #5403).

The one-look start, the sandbox run and the dry run each imported the whole
delivery wiring for one name. The command line now hands the wiring in, and
these tests keep the import from coming back.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org import cli
from dev_org.entries.commands import wiring
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_wiring

_COMMANDS = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org" / "entries" / "commands"
#: The three commands, by their file below the package's ``entries`` folder.
_HANDED = ("commands/work/loop_once", "commands/sandbox", "cli/dry_run")


def _imported_names(path: pathlib.Path) -> set[str]:
    """Every module and imported name a source file's import lines name."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_three_commands_no_longer_import_the_delivery_wiring() -> None:
    """AC1, AC2: none of the three commands names the delivery wiring on an import line."""
    importing = [
        name
        for name in _HANDED
        if "dev_org.service.delivery.delivery_wiring" in _imported_names(_COMMANDS.parent / f"{name}.py")
    ]
    assert importing == []


def test_the_one_look_start_no_longer_imports_the_look_wiring() -> None:
    """Issue #5427 AC1, AC2: the one-look start names the look wiring on no import line."""
    imported = _imported_names(_COMMANDS / "work" / "loop_once.py")
    assert not any(name.startswith("dev_org.service.board.look_wiring") for name in imported)


def test_the_command_line_hands_in_the_attempt_parts() -> None:
    """Issue #5427 AC1: loading the command line leaves the attempt parts where the commands read them."""
    assert cli is not None
    assert wiring.attempt_parts() is look_wiring.ATTEMPT_PARTS


def test_attempt_parts_before_any_hand_in_say_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #5427: parts read before the command line loaded fail plainly, naming who hands them in."""
    monkeypatch.setattr(wiring, "_parts", [])
    with pytest.raises(RuntimeError, match=r"dev_org\.cli"):
        wiring.attempt_parts()


def test_the_command_line_hands_in_the_delivery_wiring() -> None:
    """AC1: loading the command line leaves the delivery wiring where the commands read it."""
    assert cli is not None
    assert wiring.delivery_wiring() is delivery_wiring


def test_sandbox_reaches_the_journal_through_a_public_name() -> None:
    """AC2: the sandbox run names the public journal, never the private one."""
    source = (_COMMANDS / "sandbox.py").read_text(encoding="utf-8")
    assert "_durable_operation_journal" not in source
    assert "durable_operation_journal()" in source


def test_the_public_journal_reads_the_private_one_at_call_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: a stand-in for the private journal is what the public name gives."""
    made = object()
    monkeypatch.setattr(delivery_wiring, "_durable_operation_journal", lambda: made)
    assert delivery_wiring.durable_operation_journal() is made


def test_a_command_before_any_hand_in_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """A command read before the command line loaded fails plainly, naming who hands the wiring in."""
    monkeypatch.setattr(wiring, "_handed", [])
    with pytest.raises(RuntimeError, match=r"dev_org\.cli"):
        wiring.delivery_wiring()


@pytest.mark.parametrize(
    "name",
    ["entries/commands/flow/flow_lessons", "entries/cli/learning_wiring", "entries/commands/merge/__init__"],
)
def test_the_flow_lessons_learning_step_and_merge_command_import_no_loop_wiring(name: str) -> None:
    """Issue #3322: these commands take their ready parts from the command line, not the loop wiring."""
    imported = _imported_names(_COMMANDS.parents[1] / f"{name}.py")
    assert not any(
        module.startswith(("dev_org.service.loop.loop_wiring", "dev_org.adapters.gateway"))
        for module in imported
    )


def test_the_command_line_hands_in_the_flow_lesson_learning_and_merge_parts() -> None:
    """Issue #3322: loading the command line leaves each command's parts where it reads them."""
    assert wiring.flow_lesson_parts() is cli.FLOW_LESSON_PARTS
    assert wiring.learning_parts() is cli.LEARNING_PARTS
    assert wiring.merge_parts() is cli.MERGE_PARTS
