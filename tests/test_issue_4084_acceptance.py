"""Issue #4084: the status, health and flow views read the config folder from settings.

The read-only views took the folder as ``service.CONFIG_DIR``, a copy of
``settings.CONFIG_DIR``, which tied them to the most depended-on module.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "commands"
VIEWS = (
    "status/__init__.py",
    "status/gather.py",
    "status/health_gather.py",
    "health.py",
    "tmux.py",
    "stats.py",
    "flow_pace.py",
    "flow_hourly.py",
)
#: The views that used nothing else from the service and dropped its import.
FREED = ("stats.py", "flow_pace.py", "flow_hourly.py")


def _imports_service(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    return any(n.module == "dev_org" and "service" in {a.name for a in n.names} for n in nodes)


@pytest.mark.parametrize("view", VIEWS)
def test_each_view_reads_the_folder_from_settings(view: str) -> None:
    text = (ROOT / view).read_text(encoding="utf-8")
    assert "service.CONFIG_DIR" not in text
    assert "settings.CONFIG_DIR" in text


def test_views_that_need_nothing_else_no_longer_import_the_service() -> None:
    assert [view for view in FREED if _imports_service(ROOT / view)] == []
    assert all(_imports_service(ROOT / view) for view in VIEWS if view not in FREED)
