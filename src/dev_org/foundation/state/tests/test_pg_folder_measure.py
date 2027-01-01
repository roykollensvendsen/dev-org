"""The PostgreSQL store's own folder stays a part of ``state`` in the quality measure (issue #3880).

Moving the store's five files into ``state/pg/`` must not change what the
quality measure reports for ``state``: the files are still counted in that
module, no new module appears for the folder, and the extra-jobs count is no
higher than the 11 measured on the commit before the move.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[5]
PARTS = ("pg_store", "pg_graph", "pg_migrations", "pg_operations", "pg_sessions")
PG_FILES = {f"foundation/state/pg/{part}.py" for part in PARTS}
#: ``state``'s extra jobs on the commit before the move (b8cb460d0~1).
EXTRA_JOBS_BEFORE_THE_MOVE = 11


@pytest.fixture(scope="module")
def state_dir(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    """The test's own state folder, so the measured document never lands in live state (issue #4885).

    The module fixtures run before the per-test one that moves the folders, so
    the child needs this folder of its own; the guard every Python child carries
    refuses a write to the operator's folders (DEL-R38, issue #4866).
    """
    return tmp_path_factory.mktemp("state")


@pytest.fixture(scope="module")
def measured(state_dir: pathlib.Path) -> dict[str, Any]:
    """The document ``dev-org quality --json`` reports for this checkout, kept in ``state_dir``."""
    command = [str(pathlib.Path(sys.executable).parent / "dev-org"), "quality", "--json"]
    env = {**os.environ, "DEVORG_STATE_DIR": str(state_dir)}
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=True, timeout=600)
    doc: dict[str, Any] = json.loads(done.stdout)
    return doc


@pytest.fixture(scope="module")
def modules(measured: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The modules of the measured document, by name."""
    return {module["module"]: module for module in measured["modules"]}


def test_the_measured_document_is_kept_in_the_tests_own_state_folder(
    measured: dict[str, Any], state_dir: pathlib.Path
) -> None:
    assert (state_dir / "quality" / f"{measured['commit']}.json").is_file()


def _grouped_files(module: dict[str, Any]) -> set[str]:
    return {name for group in module["jobs"]["groups"]["by_imports"] for name in group}


def test_the_store_folder_is_measured_inside_state_not_as_a_module_of_its_own(
    modules: dict[str, dict[str, Any]],
) -> None:
    # trace_records moved inside state as a module of its own (ADR-DEV-047); the store's folder is not one.
    assert [name for name in modules if name.startswith("foundation.state.pg")] == []
    assert PG_FILES - _grouped_files(modules["foundation.state"]) == set()


def test_state_has_no_more_extra_jobs_than_before_the_move(modules: dict[str, dict[str, Any]]) -> None:
    state = modules["foundation.state"]
    assert state["jobs"]["extra_jobs"] <= EXTRA_JOBS_BEFORE_THE_MOVE
    assert (state["over_10"], state["upward_imports"], state["in_cycle"]) == (0, 0, False)
