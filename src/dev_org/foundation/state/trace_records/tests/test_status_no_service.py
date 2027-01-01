"""The status command reads its names where they are defined, not through the service (issue #4490).

The service wires the loop and the deliveries; importing it only for the
config folder, the trace readers, the memory store and the board reader took
all of that along to ``status``, ``health``, ``show`` and ``needs``.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.entries.commands import status
from dev_org.entries.commands.status import gather, health_gather
from dev_org.foundation.state.trace_records import recovery, trace
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

STATUS = pathlib.Path(__file__).resolve().parents[6] / "src" / "dev_org" / "entries" / "commands" / "status"


def _service_imports(path: pathlib.Path) -> list[int]:
    """The lines of ``path`` that import ``dev_org.service.loop.service``, in any form."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Import) and _names_service(node)]
    froms = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    return lines + [node.lineno for node in froms if _from_service(node)]


def _names_service(node: ast.Import) -> bool:
    return any(alias.name.startswith("dev_org.service.loop.service") for alias in node.names)


def _from_service(node: ast.ImportFrom) -> bool:
    if (node.module or "").startswith("dev_org.service.loop.service"):
        return True
    return node.module == "dev_org" and any(alias.name == "service" for alias in node.names)


def test_no_status_command_file_imports_the_service() -> None:
    files = sorted(STATUS.glob("*.py"))
    found = {path.name: _service_imports(path) for path in files}
    assert files
    assert not {name: lines for name, lines in found.items() if lines}


def test_each_name_comes_from_the_module_that_defines_it() -> None:
    assert vars(status)["read_trace_records"] is trace.read_trace_records
    assert vars(status)["RawTraceTail"] is trace.RawTraceTail
    assert vars(health_gather)["load_trace"] is trace.load_trace
    assert vars(health_gather)["RecoveryStore"] is recovery.RecoveryStore
    assert vars(gather)["settings"] is settings
    assert vars(health_gather)["board_wiring"] is board_wiring


def test_the_status_trace_sits_in_the_settings_config_folder() -> None:
    assert vars(gather)["_trace"]() == settings.CONFIG_DIR / "follow.jsonl"
