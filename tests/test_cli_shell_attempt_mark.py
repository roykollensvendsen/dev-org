"""The shell every command prints through reads the attempt mark from the core (issue #3593)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import dev_org
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality

ROOT = Path(dev_org.__file__).parent
SHELL = ROOT / "entries" / "cli" / "cli_shell.py"
NOTE = Path(__file__).resolve().parents[1] / "docs" / "design" / "shortcut-imports.md"


def _imports(tree: ast.Module) -> set[str]:
    """Every name imported anywhere in ``tree``, with ``from a import b`` read as ``a.b``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{'.' * node.level}{node.module or ''}.{alias.name}" for alias in node.names)
    return names


def test_the_shell_reads_the_attempt_mark_from_the_core() -> None:
    """AC1: the mark comes from the core contract, and the command line still loads on its own."""
    imports = _imports(ast.parse(SHELL.read_text(encoding="utf-8")))
    assert "dev_org.model.contracts.adapter_contracts.engine.ATTEMPT_ENV" in imports
    assert not {name for name in imports if f"{name}.".startswith(("dev_org.adapters.agents.", "."))}
    # A fresh process, because this one has already loaded the modules in some other order.
    loaded = subprocess.run(
        [sys.executable, "-c", "import dev_org.cli"], capture_output=True, text=True, check=False
    )
    assert loaded.returncode == 0, loaded.stderr


def test_the_shell_holds_no_shortcut() -> None:
    """AC2: the quality measure over the whole package lists no shortcut in the shell."""
    modules = quality.measure(ROOT, None, adapter=PythonAdapter())["modules"]
    assert [m["shortcut_lines"] for m in modules if m["module"] == "entries.cli.cli_shell"] == [[]]


def test_the_shell_row_is_marked_done() -> None:
    """AC3: the note's one row for the shell says which issue removed the shortcut."""
    lines = NOTE.read_text(encoding="utf-8").splitlines()
    rows = [line for line in lines if line.startswith("| `src/dev_org/entries/cli/cli_shell.py` |")]
    assert len(rows) == 1
    assert rows[0].endswith("| agents (done, issue #3593) |")
