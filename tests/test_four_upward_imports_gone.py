"""The four imports that reached a higher layer stay gone (issue #2229).

The store of records and the machine counter once imported the core, and the
loop's services and its control imported the command shell. Each import now
points down or sideways, and these tests keep it that way.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.quality_profile import CLEAN

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


def _imported_modules(path: pathlib.Path) -> set[str]:
    """Every ``dev_org`` module the file names in an import, without the prefix."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.update(_from_names(node.module, node.names))
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return {name.removeprefix("dev_org.") for name in found if name.startswith("dev_org.")}


def _from_names(module: str, names: list[ast.alias]) -> list[str]:
    """``from a import b`` names ``a``, and ``a.b`` too when b is a module of its own."""
    return [module] + [f"{module}.{alias.name}" for alias in names if _is_module(f"{module}.{alias.name}")]


def _is_module(name: str) -> bool:
    relative = pathlib.Path(*name.removeprefix("dev_org.").split("."))
    return (SRC / relative).is_dir() or (SRC / relative).with_suffix(".py").is_file()


def _files(folder: str) -> list[pathlib.Path]:
    target = SRC / folder
    return sorted(target.rglob("*.py")) if target.is_dir() else [SRC / f"{folder}.py"]


def _upward(folder: str) -> list[str]:
    """The imports of ``folder`` that land in a layer ranked above its own."""
    own = CLEAN.ranks[CLEAN.layer_of(folder)]
    found: list[str] = []
    for path in _files(folder):
        found.extend(f"{path.relative_to(SRC)} -> {name}" for name in sorted(_above(path, own)))
    return found


def _above(path: pathlib.Path, own: int) -> set[str]:
    return {name for name in _imported_modules(path) if CLEAN.ranks.get(CLEAN.layer_of(name), 0) > own}


def test_the_store_of_records_and_the_machine_counter_import_nothing_above_them() -> None:
    assert _upward("state") == []
    assert _upward("runtime") == []


def test_the_loop_services_and_their_control_do_not_import_the_command_shell() -> None:
    assert _upward("service") == []
    assert _upward("loop_control") == []
    assert "cli_shell" not in _imported_modules(SRC / "service.py")


def test_the_check_catches_an_import_of_a_higher_layer() -> None:
    assert CLEAN.ranks[CLEAN.layer_of("core.limits")] > CLEAN.ranks[CLEAN.layer_of("state")]
    assert CLEAN.ranks[CLEAN.layer_of("cli_shell")] > CLEAN.ranks[CLEAN.layer_of("service")]
