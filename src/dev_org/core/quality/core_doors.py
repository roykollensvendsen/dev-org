"""Each import from an interface straight into a core module past its door (issue #3941).

The interfaces (the commands, the terminal view, the voice plugin and the
api) should reach the core through its front doors: a ``core.<name>_door``
module or the service layer. This module lists every other import from an
interface into ``core.<name>``, type-only imports included, in each module's
``core_import_lines``, and counts them in ``core_imports``. The count is a
ratchet measure: it may fall on a branch, never rise above the merge-base
with main, so it shrinks as the door slices land.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dev_org.core.adapter_contracts.language import FileFacts

#: The module record's field that lists its direct core imports.
FIELD = "core_import_lines"
#: The module record's field that counts them.
COUNT = "core_imports"
#: The layers people and programs talk to dev-org through.
INTERFACES = frozenset({"commands", "tui", "voice", "api"})
#: Where an import goes when the core module has no door of its own.
SERVICE = "dev_org.service"


def _named(facts: FileFacts) -> list[tuple[str, int | None]]:
    """Every import of the file with its line, the type-only ones included."""
    out: list[tuple[str, int | None]] = []
    for names, lines in ((facts.imports, facts.import_lines), (facts.type_imports, facts.type_import_lines)):
        found = names or ()
        out += zip(found, lines or (None,) * len(found), strict=False)
    return out


def door_for(name: str, known: set[str]) -> str:
    """The door to use instead of ``name``: the core module's own door, else the service layer."""
    door = f"core.{name.split('.')[1]}_door"
    return f"dev_org.{door}" if door in known else SERVICE


def _past_door(name: str) -> bool:
    parts = name.split(".")
    return len(parts) > 1 and parts[0] == "core" and not parts[1].endswith("_door")


def found_in(facts: FileFacts, module: str, layer: dict[str, str], known: set[str]) -> list[dict[str, Any]]:
    """The direct core imports of one file of ``module``, each with the door to use instead."""
    if layer[module] not in INTERFACES:
        return []
    return [
        {"file": facts.path, "line": line, "name": name, "door": door_for(name, known)}
        for name, line in _named(facts)
        if _past_door(name)
    ]


def new_imports(base: list[dict[str, Any]], head: list[dict[str, Any]]) -> list[str]:
    """The direct core imports of ``head`` that ``base`` did not hold, each naming its door."""
    held = Counter(str(e["name"]) for e in base)
    out = []
    for entry in head:
        if held[str(entry["name"])]:
            held[str(entry["name"])] -= 1
            continue
        out.append(f"{entry['file']}:{entry['line']} imports dev_org.{entry['name']}; use {entry['door']}")
    return out
