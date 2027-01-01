"""Each import that points up a layer, named by file and line (issue #2509).

The quality document counts a module's upward imports in ``upward_imports``.
This module lists them in ``upward_lines``: the importing file and line, the
dotted name, the module it lands in, and the two layers. A cleanup issue can
then name its import, and the ratchet can say which new import to fix.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.contracts.adapter_contracts.language import FileFacts

#: The module record's field that lists its upward imports.
FIELD = "upward_lines"


def found_in(
    facts: FileFacts,
    module: str,
    target: Callable[[str], str | None],
    layer: dict[str, str],
    rank: dict[str, int],
) -> list[dict[str, Any]]:
    """The upward imports of one file of ``module``; ``target`` maps an import name to its module."""
    names = facts.imports or ()
    lines = facts.import_lines or (None,) * len(names)
    out = []
    for name, line in zip(names, lines, strict=False):
        to = target(name)
        if to is None or to == module or rank[to] <= rank[module]:
            continue
        entry = {"file": facts.path, "line": line, "name": name, "to": to}
        out.append(entry | {"from_layer": layer[module], "to_layer": layer[to]})
    return out


def _key(entry: dict[str, Any]) -> tuple[str, str]:
    """What keeps an import the same across a move or an edit above it: its name and target."""
    return str(entry["name"]), str(entry["to"])


def new_imports(base: list[dict[str, Any]], head: list[dict[str, Any]]) -> list[str]:
    """The upward imports of ``head`` that ``base`` did not hold, as ``file:line imports target``."""
    held = Counter(_key(e) for e in base)
    out = []
    for entry in head:
        key = _key(entry)
        if held[key]:
            held[key] -= 1
            continue
        out.append(f"{entry['file']}:{entry['line']} imports {entry['to']}")
    return out


def listed(doc: dict[str, Any], modules: set[str], field: str = FIELD) -> list[dict[str, Any]]:
    """The imports listed under ``field`` for ``modules`` in ``doc``; an older document may list none."""
    return [e for m in doc["modules"] if m["module"] in modules for e in m.get(field) or ()]
