"""The line-fitting helpers stand alone, below both the follow view and the command line.

The follow view must not import the command line (issue #2160), and the
command line must not depend on the follow view just to measure a line
(issue #4203): both take the helpers from a module that imports nothing
from dev-org.
"""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core.observe.quality.quality.profile import CLEAN
from dev_org.entries.cli import cli_view
from dev_org.foundation.support import text_fit
from dev_org.service.journal.follow.steps import _fitted_lines

SRC = Path(__file__).resolve().parents[6] / "src" / "dev_org"
FOLLOW = SRC / "service" / "journal" / "follow"

MOVED = (
    "display_width",
    "wrap",
    "cut",
    "view_width",
    "ascii_marks",
    "clock",
    "clock_seconds",
    "zone_name",
    "degraded_log_banner",
)


def _imported_modules(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_the_follow_view_does_not_import_the_command_line() -> None:
    imports = {path.name: _imported_modules(path) for path in sorted(FOLLOW.glob("*.py"))}
    assert [name for name, modules in imports.items() if "dev_org.entries.cli.cli_view" in modules] == []


def test_the_text_helpers_import_nothing_from_dev_org() -> None:
    imports = _imported_modules(SRC / "foundation" / "support" / "text_fit.py")
    assert [name for name in imports if name.startswith("dev_org")] == []
    assert not (FOLLOW / "text_fit.py").exists()
    assert CLEAN.members["foundation.support.text_fit"] == "support"


def test_the_command_view_does_not_depend_on_the_follow_view() -> None:
    imports = _imported_modules(SRC / "entries" / "cli" / "cli_view.py")
    assert [name for name in imports if name.startswith("dev_org.service.journal.follow")] == []


def test_a_long_line_is_fitted_as_before() -> None:
    for name in MOVED:
        assert getattr(cli_view, name) is getattr(text_fit, name)
    long_line = "step " + "word " * 30
    assert cli_view.cut(long_line, 20) == "step word word word…"
    assert cli_view.cut(long_line, 20, ascii_marks=True) == "step word word wo..."
    assert cli_view.wrap("alpha beta gamma delta", 11, indent=2) == ["alpha beta", "  gamma", "  delta"]
    fitted = _fitted_lines([long_line], width=40)
    assert all(cli_view.display_width(line) <= 40 for line in fitted)
