"""The quality command reads code through one language door in the service layer (issue #3572).

The door :mod:`dev_org.service.journal.quality_reading` chooses the language adapter for a
checkout; no file under ``commands/`` names an adapter (issue #3377, issue #3600).
"""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.service.journal import quality_reading

SRC = Path(__file__).resolve().parents[5] / "src" / "dev_org"
AGENTS = "dev_org.adapters.agents"
QUALITY_ADAPTERS = {
    "dev_org.adapters.agents.quality_python",
    "dev_org.adapters.agents.quality_rust",
}


def _from_names(node: ast.ImportFrom) -> set[str]:
    """``from <package> import x`` names the module ``x`` when it is one; any other names its module.

    The layer folders hold the modules in domain packages (ADR-DEV-047), so a door
    is imported as ``from dev_org.service.journal import quality_reading``; a name
    from inside a module's own package, as a quality adapter's, names that package.
    """
    module = node.module or ""
    if module == "dev_org" or (module.startswith("dev_org.") and module.count(".") <= 2):
        folder = SRC.parent.joinpath(*module.split("."))
        found = {
            f"{module}.{alias.name}"
            for alias in node.names
            if (folder / f"{alias.name}.py").is_file() or (folder / alias.name).is_dir()
        }
        if found:
            return found
    return {module}


def _imported(path: Path) -> set[str]:
    """Every module ``path`` imports, at the top or inside a function."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names |= _from_names(node)
    return names


def _quality_adapters(path: Path) -> set[str]:
    """The quality adapters ``path`` imports, or a module inside one of them."""
    return {n for n in _imported(path) if ".".join(n.split(".")[:4]) in QUALITY_ADAPTERS}


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_no_command_imports_a_quality_adapter() -> None:
    """Issue #3572 AC1: the old wiring file is gone and no command names a quality adapter."""
    commands = SRC / "entries" / "commands"
    assert not (commands / "quality_wiring.py").exists()
    offenders = {p.name: _quality_adapters(p) for p in commands.rglob("*.py")}
    assert {name: found for name, found in offenders.items() if found} == {}
    assert "dev_org.service.journal.quality_reading" in _imported(commands / "quality" / "__init__.py")


def test_the_door_is_where_the_concrete_adapters_are_named() -> None:
    assert _quality_adapters(SRC / "service" / "journal" / "quality_reading.py") == QUALITY_ADAPTERS


def test_each_checkout_gets_its_own_language_adapter(tmp_path: Path) -> None:
    """Issue #3572 AC2: a Rust crate is read as Rust, a Python package as Python."""
    crate = _write(tmp_path / "crate", {"Cargo.toml": '[package]\nname = "trial"\n', "src/lib.rs": ""})
    package = _write(tmp_path / "package", {"pyproject.toml": '[project]\nname = "trial"\n'})
    assert isinstance(quality_reading.adapter_for(crate), RustAdapter)
    assert quality_reading.is_rust_adapter(quality_reading.adapter_for(crate))
    assert isinstance(quality_reading.adapter_for(package), PythonAdapter)
    assert not quality_reading.is_rust_adapter(quality_reading.adapter_for(package))


def test_the_language_door_sits_in_the_service_layer() -> None:
    """Issue #3572 AC3: the door's imports of the adapters and the core point down, never up."""
    clean = quality_profile.CLEAN
    layer = clean.layer_of("service.journal.quality_reading")
    assert layer == "service"
    for lower in ("agents", "core"):
        assert clean.ranks[lower] < clean.ranks[layer]
        assert lower in clean.paths[layer]
    assert clean.ranks[layer] < clean.ranks[clean.layer_of("entries.commands")]
