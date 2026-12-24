"""The PostgreSQL store's own folder stays a part of ``state`` in the quality measure (issue #3880).

Moving the store's five files into ``state/pg/`` must not change what the
quality measure reports for ``state``: the files are still counted in that
module, no new module appears for the folder, and the extra-jobs count is no
higher than the 11 measured on the commit before the move.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).parent.parent
PARTS = ("pg_store", "pg_graph", "pg_migrations", "pg_operations", "pg_sessions")
PG_FILES = {f"state/pg/{part}.py" for part in PARTS}
#: ``state``'s extra jobs on the commit before the move (b8cb460d0~1).
EXTRA_JOBS_BEFORE_THE_MOVE = 11


@pytest.fixture(scope="module")
def modules() -> dict[str, dict[str, Any]]:
    """The modules ``dev-org quality --json`` reports for this checkout, by name."""
    command = [str(pathlib.Path(sys.executable).parent / "dev-org"), "quality", "--json"]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True, timeout=600)
    return {module["module"]: module for module in json.loads(done.stdout)["modules"]}


def _grouped_files(module: dict[str, Any]) -> set[str]:
    return {name for group in module["jobs"]["groups"]["by_imports"] for name in group}


def test_the_store_folder_is_measured_inside_state_not_as_a_module_of_its_own(
    modules: dict[str, dict[str, Any]],
) -> None:
    assert [name for name in modules if name.startswith("state.")] == []
    assert PG_FILES - _grouped_files(modules["state"]) == set()


def test_state_has_no_more_extra_jobs_than_before_the_move(modules: dict[str, dict[str, Any]]) -> None:
    state = modules["state"]
    assert state["jobs"]["extra_jobs"] <= EXTRA_JOBS_BEFORE_THE_MOVE
    assert (state["over_10"], state["upward_imports"], state["in_cycle"]) == (0, 0, False)
