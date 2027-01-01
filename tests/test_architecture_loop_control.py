"""Loop control never imports the attempts (issue #2493, ADR-DEV-012).

The module map puts loop control below the attempts. The service builds the
attempt parts and the commands hand them in, so no file under
``src/dev_org/service/loop/loop_control/`` may import ``dev_org.service.delivery.attempts`` again.
"""

from __future__ import annotations

import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
FORBIDDEN = "dev_org.service.delivery.attempts"


def _imported(tree: ast.AST) -> list[str]:
    """Every module name an import statement in ``tree`` reaches."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def attempts_imports(folder: pathlib.Path) -> list[str]:
    """``path: module`` for each import of the attempts in ``folder``'s Python files."""
    found: list[str] = []
    for path in sorted(folder.rglob("*.py")):
        names = _imported(ast.parse(path.read_text(encoding="utf-8")))
        found.extend(f"{path.name}: {name}" for name in names if _is_attempts(name))
    return found


def _is_attempts(name: str) -> bool:
    """Whether the module name ``name`` is the attempts or a part of it."""
    return name == FORBIDDEN or name.startswith(f"{FORBIDDEN}.")


def test_loop_control_never_imports_the_attempts() -> None:
    assert attempts_imports(SRC / "service" / "loop" / "loop_control") == []


def test_the_rule_catches_an_attempts_import(tmp_path: pathlib.Path) -> None:
    (tmp_path / "start.py").write_text(
        "from dev_org.service.delivery.attempts.records import load_attempts\n", encoding="utf-8"
    )
    (tmp_path / "other.py").write_text(
        "import dev_org.service.delivery.attempts\nfrom dev_org.service.delivery import attempts\n",
        encoding="utf-8",
    )
    found = attempts_imports(tmp_path)
    assert "start.py: dev_org.service.delivery.attempts.records" in found
    assert "other.py: dev_org.service.delivery.attempts" in found
    assert len({line.split(":")[0] for line in found}) == 2
