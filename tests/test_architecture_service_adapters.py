"""The service's imports of the adapter layers only go down (issue #3745, epic #3322).

Epic #3322 asks that the core, meaning ``src/dev_org/service/loop/service.py`` and ``core/``,
import no adapter layer (``dev_org.adapters.agents`` or ``dev_org.adapters.gateway``). ``core/``
already imports none; the service still imports the modules on ``ALLOWED``.
This guard reads the service's imports with :mod:`ast`: an adapter module that
is not on ``ALLOWED`` is refused with its file, line and module, and an entry
on ``ALLOWED`` that the service no longer imports is refused too, so each slice
that takes an import out also takes its row out, and the list only shrinks.
"""

from __future__ import annotations

import ast
import pathlib

__all__ = ["ADAPTER_LAYERS", "ALLOWED", "SERVICE", "SRC", "new_imports", "stale_entries"]

ROOT = pathlib.Path(__file__).parent.parent
#: The folder that holds the ``dev_org`` package.
SRC = ROOT / "src"
#: The service file this guard reads, relative to ``SRC``.
SERVICE = pathlib.Path("dev_org") / "service" / "loop" / "service.py"
#: The adapter layers the core may not import.
ADAPTER_LAYERS = ("dev_org.adapters.agents", "dev_org.adapters.gateway")

#: The adapter modules the service still imports, as main imported them at f710d9fd.
#: Each slice that takes one out removes its row in the same pull request.
#: The session history reader's move (issue #4035) took out the last two.
ALLOWED: tuple[str, ...] = ()


def _is_adapter(module: str) -> bool:
    return any(module == layer or module.startswith(layer + ".") for layer in ADAPTER_LAYERS)


def _is_module(src: pathlib.Path, dotted: str) -> bool:
    path = src.joinpath(*dotted.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


def _from_targets(src: pathlib.Path, node: ast.ImportFrom) -> list[str]:
    """The modules a ``from`` import reads: a named submodule counts as itself."""
    base = node.module or ""
    named = [f"{base}.{alias.name}" for alias in node.names]
    submodules = [name for name in named if _is_module(src, name)]
    return submodules if len(submodules) == len(named) else [base, *submodules]


def _node_targets(src: pathlib.Path, node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.level == 0:
        return _from_targets(src, node)
    return []


def adapter_imports(src: pathlib.Path, service: pathlib.Path = SERVICE) -> dict[str, int]:
    """Each adapter module the service imports, with the first line that imports it."""
    tree = ast.parse((src / service).read_text(encoding="utf-8"))
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        for module in _node_targets(src, node):
            if _is_adapter(module):
                line = getattr(node, "lineno", 0)
                found[module] = min(found.get(module, line), line)
    return found


def new_imports(src: pathlib.Path, allowed: tuple[str, ...], service: pathlib.Path = SERVICE) -> list[str]:
    """One refusal, naming file, line and module, for each adapter import not on the allowed list."""
    found = adapter_imports(src, service)
    refused = sorted((line, module) for module, line in found.items() if module not in allowed)
    return [
        f"{service.as_posix()}:{line} imports the adapter module {module}, which is not on the allowed "
        "list; the core imports no adapter layer (epic #3322), so let a caller pass the adapter in"
        for line, module in refused
    ]


def stale_entries(src: pathlib.Path, allowed: tuple[str, ...], service: pathlib.Path = SERVICE) -> list[str]:
    """The allowed entries the service no longer imports, which must leave the list."""
    found = adapter_imports(src, service)
    return [module for module in allowed if module not in found]


def _write(src: pathlib.Path, name: str, source: str) -> None:
    path = src / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def _made_up_tree(src: pathlib.Path) -> None:
    for name in (
        "dev_org/__init__.py",
        "dev_org/adapters/__init__.py",
        "dev_org/adapters/gateway/__init__.py",
        "dev_org/adapters/agents/__init__.py",
    ):
        _write(src, name, "")
    _write(src, "dev_org/adapters/gateway/clock.py", "")
    _write(src, "dev_org/adapters/agents/registry.py", "")


def test_a_new_adapter_import_in_a_made_up_service_is_refused(tmp_path: pathlib.Path) -> None:
    _made_up_tree(tmp_path)
    source = (
        '"""Made up."""\n\n'
        "from dev_org.adapters.gateway import clock\n"
        "from dev_org.adapters.agents.registry import find\n"
        "from dev_org.model.board.board import Board\n"
        "def later():\n"
        "    import dev_org.adapters.gateway.github\n"
    )
    _write(tmp_path, SERVICE.as_posix(), source)

    refused = new_imports(tmp_path, allowed=("dev_org.adapters.gateway.clock",))
    assert len(refused) == 2
    service = SERVICE.as_posix()
    assert refused[0].startswith(f"{service}:4 imports the adapter module dev_org.adapters.agents.registry,")
    assert refused[1].startswith(f"{service}:7 imports the adapter module dev_org.adapters.gateway.github,")


def test_an_allowed_entry_the_made_up_service_no_longer_imports_is_refused(tmp_path: pathlib.Path) -> None:
    _made_up_tree(tmp_path)
    _write(tmp_path, SERVICE.as_posix(), "from dev_org.adapters.gateway import clock\n")

    allowed = ("dev_org.adapters.agents.registry", "dev_org.adapters.gateway.clock")
    assert new_imports(tmp_path, allowed) == []
    assert stale_entries(tmp_path, allowed) == ["dev_org.adapters.agents.registry"]


def test_the_real_service_imports_only_the_allowed_adapter_modules() -> None:
    refused = new_imports(SRC, ALLOWED)
    assert not refused, "; ".join(refused)


def test_every_allowed_adapter_module_is_still_imported_by_the_real_service() -> None:
    stale = stale_entries(SRC, ALLOWED)
    assert not stale, "the service no longer imports these; drop them from ALLOWED: " + ", ".join(stale)
    assert list(ALLOWED) == sorted(ALLOWED)


def test_the_service_imports_no_board_read_adapter() -> None:
    """The board wiring, not the service, builds the board reads (issue #3850)."""
    found = sorted(adapter_imports(SRC))
    assert [module for module in found if module.startswith("dev_org.adapters.gateway.board_read")] == []
