"""The interfaces reach the core through small front doors (issue #3323, epic #3322).

The commands, the terminal view, voice and the api import the core's
service layer and the core's common part. Every direct import of another
core module ties an interface to that module's insides. This guard counts
those imports, so the count can fall but never rise, and checks that the
code-quality measure, the first area with its own door, is reached only
through ``dev_org.quality_door``.

The areas still imported directly, most used first, with the door each
should go through (issue #3323, criterion 1): quality (``quality_door``,
done), flow (a flow door), delivery (a delivery door), log (a log door),
limits (a limits door), views (a views door), and then the small areas
(merge, split, hub checks, status, scenario, work view, and the rest), which
a later slice gives a door each when it moves them.
"""

from __future__ import annotations

import ast
import collections
import pathlib

from dev_org.core.quality import profile as quality_profile

SRC = pathlib.Path(__file__).parent.parent / "src" / "dev_org"
INTERFACES = frozenset({"commands", "tui", "voice", "api"})
PROFILE = quality_profile.CLEAN

#: Direct interface imports into the core after the quality door (issue #3323).
#: Lower it when an area gets its door; never raise it.
DIRECT_IMPORT_CEILING = 123


def _layer(module: str) -> str:
    """The layer of ``module``: its own entry, else the nearest parent's that the profile names."""
    parts = module.split(".")
    for end in range(len(parts), 0, -1):
        name = ".".join(parts[:end])
        if name in PROFILE.members:
            return PROFILE.members[name]
    return PROFILE.default_layer


def _targets(node: ast.AST) -> list[str]:
    """The ``dev_org.core`` modules one import statement names, without the ``dev_org.`` prefix."""
    if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
        if node.module == "dev_org.core":
            return [f"core.{alias.name}" for alias in node.names]
        return [node.module.removeprefix("dev_org.")] if node.module.startswith("dev_org.core.") else []
    if isinstance(node, ast.Import):
        return [a.name.removeprefix("dev_org.") for a in node.names if a.name.startswith("dev_org.core.")]
    return []


def _interface_modules() -> list[tuple[str, pathlib.Path]]:
    """Every module of an interface layer, by its dotted name below ``dev_org``."""
    found = []
    for path in sorted(SRC.rglob("*.py")):
        name = ".".join(path.relative_to(SRC).with_suffix("").parts)
        if _layer(name) in INTERFACES:
            found.append((name, path))
    return found


def direct_core_imports() -> collections.Counter[str]:
    """Per core area, how many imports the interfaces take straight into it."""
    areas: collections.Counter[str] = collections.Counter()
    for _name, path in _interface_modules():
        for node in ast.walk(ast.parse(path.read_text())):
            for target in _targets(node):
                if _layer(target) == "core":
                    areas[target.split(".")[1]] += 1
    return areas


def test_direct_interface_imports_into_the_core_never_rise() -> None:
    """The count of direct interface imports into the core stays at or below its ceiling."""
    areas = direct_core_imports()
    total = sum(areas.values())
    busiest = ", ".join(f"{area} {count}" for area, count in areas.most_common(6))
    assert total <= DIRECT_IMPORT_CEILING, (
        f"the interfaces import the core directly {total} times, above the ceiling of "
        f"{DIRECT_IMPORT_CEILING}; take the area through its door in the service layer "
        f"(busiest areas: {busiest})"
    )


def test_the_interfaces_reach_the_quality_measure_only_through_its_door() -> None:
    """No interface module imports ``dev_org.core.quality`` except through ``dev_org.quality_door``."""
    assert direct_core_imports()["quality"] == 0


def test_the_quality_door_sits_in_the_service_layer() -> None:
    """The door is service-layer composition, so interfaces may import it."""
    assert _layer("quality_door") == "service"
