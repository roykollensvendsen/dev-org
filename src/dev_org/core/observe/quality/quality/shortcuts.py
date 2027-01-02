"""Each import that skips the core, named by file and line (issue #3420).

A shortcut is an import from an interface layer (the commands, the terminal
view, the voice and the api) straight into an adapter layer (the agents, the
gateway and the machines), past the core and the service that should stand
between them (epic #3322). The quality document lists them per module in
``shortcut_lines`` and counts them in each module's and the system record's
``shortcuts``. The module count is a ratchet measure: it may fall on a branch,
never rise above the merge-base with main (issue #3505).

The system record's ``command_fan_out`` gives the fan-out of each command the
profile watches, and each area's sum, so the commands' growth can be read on
any checkout; a pull request that raises one is warned (issue #6936).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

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


#: The system record's field with the watched commands' fan-out (issue #6936).
FAN_OUT = "command_fan_out"


def command_fan_out(
    adjacency: Mapping[str, set[str]], areas: Mapping[str, tuple[str, ...]], measured: set[str]
) -> dict[str, Any]:
    """Each watched command's fan-out and imported modules, and each area's sum of them.

    A command that is not among the ``measured`` modules is left out, and so
    is an area none of whose commands is measured.
    """
    names = sorted({m for commands in areas.values() for m in commands if m in measured})
    modules = {
        m: {"fan_out": len(adjacency.get(m, ())), "imports": sorted(adjacency.get(m, ()))} for m in names
    }
    sums = {}
    for area, commands in areas.items():
        present = [modules[m]["fan_out"] for m in commands if m in modules]
        if present:
            sums[area] = sum(present)
    return {"modules": modules, "areas": sums}


def _watched(doc: Mapping[str, Any]) -> dict[str, Any]:
    return dict(((doc.get("system") or {}).get(FAN_OUT) or {}).get("modules") or {})


def fan_out_rises(base: Mapping[str, Any], head: Mapping[str, Any]) -> list[str]:
    """One line per watched command whose fan-out ``head`` raises over ``base``, naming the new imports."""
    old = _watched(base)
    lines = []
    for name, now in sorted(_watched(head).items()):
        before = old.get(name)
        if before is None or now["fan_out"] <= before["fan_out"]:
            continue
        added = ", ".join(f"`{m}`" for m in now["imports"] if m not in before["imports"])
        lines.append(f"- `{name}`: fan-out {before['fan_out']} to {now['fan_out']}, new imports {added}.")
    return lines
