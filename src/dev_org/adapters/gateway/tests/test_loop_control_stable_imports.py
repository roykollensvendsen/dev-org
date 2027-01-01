"""Loop control leans on no module less stable than itself (issue #5006).

At the merge-base ``dev-org quality --json`` measured loop control at
instability 0.48, with three stable-dependencies breaks: imports of
``delivery_work_wiring`` (0.67), ``gateway`` (0.64) and ``workspace_wiring``
(0.60). The caller now hands the two wiring readers in, and the seam names
moved down to the core's common part.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.gateway import board_dir, engine_script, github_dir
from dev_org.model.contracts.adapter_contracts import seam_names
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_work_wiring
from dev_org.service.hosts import workspace_wiring
from dev_org.service.loop import loop_control

#: The three modules loop control imported at the merge-base, each less stable than it.
BREAKS_BEFORE = {
    "dev_org.service.delivery.delivery_work_wiring": 0.67,
    "dev_org.adapters.gateway": 0.64,
    "dev_org.service.hosts.workspace_wiring": 0.60,
}
LOOP_CONTROL_INSTABILITY = 0.48


def _imported_modules() -> set[str]:
    folder = pathlib.Path(str(loop_control.__file__)).parent
    names: set[str] = set()
    for path in folder.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
                names.update(f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
    return names


def test_loop_control_imports_none_of_its_three_former_breaks() -> None:
    assert all(instability > LOOP_CONTROL_INSTABILITY for instability in BREAKS_BEFORE.values())
    imported = _imported_modules()
    for module in BREAKS_BEFORE:
        assert not [name for name in imported if name == module or name.startswith(module + ".")], module


def test_the_caller_hands_in_the_wiring_readers() -> None:
    parts = look_wiring.ATTEMPT_PARTS
    assert parts.engine_processes is workspace_wiring.engine_processes
    assert parts.measure_delivery is delivery_work_wiring.delivery_work_measure


def test_the_gateway_reads_the_seam_names_from_the_core() -> None:
    assert board_dir.BOARD_DIR_ENV == seam_names.BOARD_DIR_ENV == "DEVORG_BOARD_DIR"
    assert engine_script.SCRIPT_ENV == seam_names.SCRIPT_ENV == "DEVORG_ENGINE_SCRIPT"
    assert github_dir.GITHUB_DIR_ENV == seam_names.GITHUB_DIR_ENV == "DEVORG_GITHUB_DIR"
