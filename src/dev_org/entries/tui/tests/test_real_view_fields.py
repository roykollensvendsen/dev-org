"""A screen never reads a field only the demo's world fills (issue #1366).

The real world ``real_world.build`` makes from the trace leaves ``places``
empty and sets only the fields an ``Issue`` or ``Session`` is born with. The
demo's world adds more, such as ``held_min``, on the fly. Two of the owner's
crashes on 17 December were a screen reading one of those directly. This
guard reads every module of the view and names each such read.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib

from dev_org.entries.tui import world as world_module

TUI = pathlib.Path(world_module.__file__).resolve().parent
#: The demo's own world fills its places and extra fields itself; every other module is a screen's.
OWNERS = {"world.py", "real_world.py"}


def _born_fields() -> set[str]:
    """Every field a record of the world (``Issue``, ``Session``, ``Hub`` and the rest) is born with."""
    names: set[str] = set()
    kinds = [k for k in vars(world_module).values() if isinstance(k, type) and dataclasses.is_dataclass(k)]
    for kind in kinds:
        names.update(f.name for f in dataclasses.fields(kind))
        names.update(n for n in vars(kind) if not n.startswith("_"))
    return names


def demo_only_fields() -> set[str]:
    """Fields the demo's world sets on its issues and sessions that the real world never sets."""
    tree = ast.parse((TUI / "world.py").read_text(encoding="utf-8"))
    born = _born_fields()
    added = set()
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        for target in targets:
            if isinstance(target, ast.Attribute) and not (
                isinstance(target.value, ast.Name) and target.value.id == "self"
            ):
                added.add(target.attr)
    return added - born


def unsafe_reads(source: str, demo_only: set[str]) -> list[tuple[int, str]]:
    """Each line that reads ``places[...]`` or a demo-only field directly, with the safe form."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Load)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "places"
        ):
            found.append((node.lineno, "world.places.get(key, {}) instead of world.places[key]"))
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr in demo_only:
            found.append((node.lineno, f'getattr(item, "{node.attr}", default) instead of item.{node.attr}'))
    return sorted(found)


def test_the_demo_only_fields_are_found() -> None:
    assert "held_min" in demo_only_fields()


def test_no_screen_reads_a_field_the_real_world_never_sets() -> None:
    demo_only = demo_only_fields()
    problems = []
    for path in sorted(TUI.glob("*.py")):
        if path.name in OWNERS:
            continue
        for line, safe in unsafe_reads(path.read_text(encoding="utf-8"), demo_only):
            problems.append(
                f"{path.relative_to(TUI.parents[2])}:{line}: the real world may lack it; use {safe}"
            )
    assert not problems, "\n".join(problems)


def test_the_guard_names_the_unsafe_forms() -> None:
    source = "a = app.world.places[p]['allow']\nb = issue.held_min\nc = getattr(issue, 'held_min', 0)\n"
    found = unsafe_reads(source, {"held_min"})
    assert [line for line, _ in found] == [1, 2]
    assert "places.get" in found[0][1]
    assert 'getattr(item, "held_min", default)' in found[1][1]
