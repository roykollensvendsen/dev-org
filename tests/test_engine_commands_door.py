"""No command imports the engines' adapters; they ask the engine door (issue #4057).

Epic #3322 wants every interface to reach the core or the service through a
small front door. The commands that use the engines ask ``dev_org.service.delivery.engine_facts``,
which the profile places in the service layer and which alone imports
``dev_org.adapters.agents``. This guard names the file and the line of any command that
imports the agents layer again, nested imports and ``from dev_org import
agents`` included.
"""

from __future__ import annotations

import ast
from pathlib import Path

import dev_org

SOURCE = Path(dev_org.__file__).parent
AGENTS = "dev_org.adapters.agents"
DOOR = "dev_org.service.delivery.engine_facts"


def _is_agents(name: str) -> bool:
    return name == AGENTS or name.startswith(AGENTS + ".")


def _names(node: ast.AST) -> list[str]:
    """The dev_org names one import node brings in, ``from a import b`` read as ``a.b``."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
        return [f"{node.module}.{alias.name}" for alias in node.names]
    return []


def agents_imports(folder: Path) -> list[str]:
    """Each import of the agents layer under ``folder``, as ``file:line: imports name``."""
    found: list[str] = []
    for path in sorted(folder.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            line = getattr(node, "lineno", 0)
            found.extend(
                f"{path.relative_to(folder)}:{line}: imports {name}"
                for name in _names(node)
                if _is_agents(name)
            )
    return found


def test_no_command_imports_the_agents_past_its_door() -> None:
    offenders = agents_imports(SOURCE / "entries" / "commands")
    assert not offenders, f"ask {DOOR} instead: " + ", ".join(offenders)


def test_the_guard_names_the_file_and_the_line(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "fine.py").write_text("from dev_org.service.delivery import engine_facts\n")
    (tmp_path / "sub" / "bad.py").write_text(
        "import os\nfrom dev_org.adapters.agents import registry\ndef f():\n    from dev_org.adapters import agents\n"
    )
    assert agents_imports(tmp_path) == [
        "sub/bad.py:2: imports dev_org.adapters.agents.registry",
        "sub/bad.py:4: imports dev_org.adapters.agents",
    ]


def _imported(path: Path) -> list[str]:
    """Every dev_org name ``path`` imports."""
    return [name for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) for name in _names(node)]


def test_the_engine_commands_ask_the_door() -> None:
    """The commands that use the engines reach them through the one door."""
    for name in ("work/__init__.py", "places.py", "message/message_wiring.py"):
        imported = _imported(SOURCE / "entries" / "commands" / name)
        assert any(target.startswith(DOOR) for target in imported), f"{name} no longer asks {DOOR}"
