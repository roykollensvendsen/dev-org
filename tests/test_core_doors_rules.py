"""The rules that decide which interface imports go past a core door (issue #3941).

These hold the small rules on their own, apart from git and the measure: what
counts as past a door, which door is named, and how a branch's imports are
matched against main's.
"""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.agents.quality_python import facts
from dev_org.core.adapter_contracts.language import FileFacts
from dev_org.core.quality import core_doors

LAYERS = {"commands.ship": "commands", "core.flow": "core", "agents.acp": "agents"}
KNOWN = {"core.merge_door", "core.merge", "core.quality.measure"}


def _facts(*names: str) -> FileFacts:
    lines = tuple(range(1, len(names) + 1))
    return FileFacts(path="x.py", lines=9, functions=(), classes=(), imports=names, import_lines=lines)


def test_a_core_module_importing_the_core_is_not_counted() -> None:
    assert core_doors.found_in(_facts("core.merge.run"), "core.flow", LAYERS, KNOWN) == []


def test_an_adapter_outside_the_interfaces_is_not_held_to_the_doors() -> None:
    assert core_doors.found_in(_facts("core.merge.run"), "agents.acp", LAYERS, KNOWN) == []


def test_a_type_only_import_is_listed_with_its_own_line() -> None:
    facts = FileFacts(
        path="x.py",
        lines=9,
        functions=(),
        classes=(),
        imports=("core.merge_door",),
        import_lines=(1,),
        type_imports=("core.merge.run",),
        type_import_lines=(6,),
    )
    found = core_doors.found_in(facts, "commands.ship", LAYERS, KNOWN)
    assert found == [{"file": "x.py", "line": 6, "name": "core.merge.run", "door": "dev_org.core.merge_door"}]


def test_each_core_import_around_a_type_checking_guard_is_counted_once() -> None:
    """The typed import and the runtime one in its ``else`` are each listed once, on their own line."""
    source = "import typing\nif typing.TYPE_CHECKING:\n    from dev_org.core.merge import run\n"
    source += "else:\n    from dev_org.core.board import load\n"
    read = facts(ast.parse(source), Path("commands/ship.py"), "dev_org", 5)
    found = core_doors.found_in(read, "commands.ship", LAYERS, KNOWN)
    assert sorted((e["name"], e["line"]) for e in found) == [("core.board.load", 5), ("core.merge.run", 3)]


def test_a_door_import_is_not_past_the_door() -> None:
    assert core_doors.found_in(_facts("core.merge_door.run"), "commands.ship", LAYERS, KNOWN) == []


def test_a_nested_core_module_is_sent_to_its_top_door_or_the_service() -> None:
    assert core_doors.door_for("core.merge.run", KNOWN) == "dev_org.core.merge_door"
    assert core_doors.door_for("core.quality.measure.measure", KNOWN) == core_doors.SERVICE


def test_a_second_copy_of_an_import_main_holds_once_is_new() -> None:
    base = [{"file": "x.py", "line": 1, "name": "core.merge.run", "door": "d"}]
    head = [*base, {"file": "x.py", "line": 7, "name": "core.merge.run", "door": "d"}]
    assert core_doors.new_imports(base, head) == ["x.py:7 imports dev_org.core.merge.run; use d"]


def test_an_import_main_holds_moved_to_another_line_is_not_new() -> None:
    """Moving a held import within its module, to a new line or file, adds nothing to the count."""
    base = [{"file": "x.py", "line": 1, "name": "core.merge.run", "door": "d"}]
    head = [{"file": "y.py", "line": 12, "name": "core.merge.run", "door": "d"}]
    assert core_doors.new_imports(base, head) == []
