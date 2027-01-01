"""Each import that skips the core, named by file and line (issue #3420).

A shortcut is an import from an interface layer (the commands, the terminal
view, the voice and the api) straight into an adapter layer (the agents, the
gateway and the machines), past the core and the service that should stand
between them (epic #3322). The quality document lists them per module in
``shortcut_lines`` and counts them in each module's and the system record's
``shortcuts``. The module count is a ratchet measure: it may fall on a branch,
never rise above the merge-base with main (issue #3505).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.contracts.adapter_contracts.language import FileFacts

#: The module record's field that lists its shortcuts.
FIELD = "shortcut_lines"
#: The system record's field that counts them.
COUNT = "shortcuts"
#: The layers people and programs talk to dev-org through.
INTERFACES = frozenset({"commands", "tui", "voice", "api"})
#: The layers that reach the world outside: engines, GitHub and machines.
ADAPTERS = frozenset({"agents", "gateway", "machines"})


def found_in(
    facts: FileFacts, module: str, target: Callable[[str], str | None], layer: dict[str, str]
) -> list[dict[str, Any]]:
    """The shortcuts of one file of ``module``; ``target`` maps an import name to its module."""
    if layer[module] not in INTERFACES:
        return []
    names = facts.imports or ()
    lines = facts.import_lines or (None,) * len(names)
    out = []
    for name, line in zip(names, lines, strict=False):
        to = target(name)
        if to is not None and layer[to] in ADAPTERS:
            out.append({"file": facts.path, "line": line, "name": name, "to": to})
    return out


def count(lines: dict[str, list[dict[str, Any]] | None]) -> int | None:
    """How many shortcuts the modules hold; ``None`` when a module's imports were not measured."""
    if any(found is None for found in lines.values()):
        return None
    return sum(len(found or ()) for found in lines.values())
