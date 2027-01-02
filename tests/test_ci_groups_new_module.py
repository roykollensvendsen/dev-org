"""A pull request that adds a module runs the layer-map and architecture tests (issue #6883).

On 02.01 PR #6871 added a module inside one declared module, so only that
module's tests ran, and main turned red on the layer-map test it never ran.
The CI planner now reads each file's status and adds the whole-tree tests
when a source module is added or removed, but not when one is only edited.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ci_changes.py"
_spec = importlib.util.spec_from_file_location("ci_changes", SCRIPT)  # scripts/ is not a package
assert _spec is not None
assert _spec.loader is not None
_ci_changes = importlib.util.module_from_spec(_spec)
sys.modules["ci_changes"] = _ci_changes  # a dataclass looks its module up by name
_spec.loader.exec_module(_ci_changes)

NEW_MODULE = "src/dev_org/foundation/support/new_thing.py"
EDITED_MODULE = "src/dev_org/foundation/support/memory_jump.py"
LAYER_MAP = "src/dev_org/core/observe/quality/quality/tests/test_quality_profile_layers.py"


def _planned_tests(diff: str) -> list[str]:
    """The tests the planner chooses for a pull request with this ``git diff --name-status``."""
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "pull_request"],
        input=diff,
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    outputs = dict(line.split("=", 1) for line in done.stdout.splitlines())
    return outputs["tests"].split()


def test_adding_a_module_selects_the_layer_map_and_architecture_tests() -> None:
    """A new file in a declared module runs the tests that read the whole tree."""
    tests = _planned_tests(f"A\t{NEW_MODULE}\n")
    assert LAYER_MAP in tests
    assert "tests/test_architecture.py" in tests


def test_adding_a_gateway_module_selects_the_gateway_guide_test() -> None:
    """A new gateway file must be named in the folder's guide, so its test runs (issue #6891)."""
    tests = _planned_tests("A\tsrc/dev_org/adapters/gateway/new_thing.py\n")
    assert "tests/test_gateway_guide.py" in tests


def test_adding_a_test_file_selects_the_guards_over_every_test() -> None:
    """A new test that reads the real home without its marker is caught on its own pull request."""
    tests = _planned_tests("A\ttests/test_child_audit_hook.py\n")
    assert "tests/test_child_home_guard.py" in tests


def test_editing_a_child_stand_in_selects_the_run_without_tools() -> None:
    """An edit to the stand-ins every child starts through runs the tests that use them."""
    tests = _planned_tests("M\ttests/child_shim/sh\n")
    assert "tests/test_suite_without_tools.py" in tests
    assert "tests/test_gateway_guide.py" in tests
    assert "tests/test_child_home_guard.py" in tests


def test_editing_a_test_or_a_note_selects_no_helper_test() -> None:
    """A test file or a note in the shared folder is no helper other tests lean on."""
    assert _ci_changes.helper_tests(["tests/test_shell_shim.py", "tests/README.md", NEW_MODULE]) == []


def test_editing_a_test_file_selects_no_test_guard() -> None:
    """An edit to a test keeps the narrow choice."""
    assert _ci_changes.guards_over_tests([]) == []
    assert _ci_changes.guards_over_tests([EDITED_MODULE]) == []


def test_editing_a_module_does_not_select_the_layer_map_test() -> None:
    """An edit to an existing module keeps the narrow choice."""
    assert LAYER_MAP not in _planned_tests(f"M\t{EDITED_MODULE}\n")


def test_removing_a_module_selects_the_layer_map_test() -> None:
    """A removed module can leave the layer map naming a folder that is gone."""
    assert LAYER_MAP in _ci_changes.structure_tests([EDITED_MODULE])


def test_a_bare_path_counts_as_an_edit() -> None:
    """A line without a status, as a local run pipes, adds nothing."""
    assert _ci_changes.read_changes([f"{NEW_MODULE}\n", f"D\t{EDITED_MODULE}\n"]) == (
        [NEW_MODULE, EDITED_MODULE],
        [EDITED_MODULE],
    )


def test_a_new_test_file_is_not_a_new_module() -> None:
    """A test added beside a module is no module the layer map must hold."""
    assert _ci_changes.structure_tests(["src/dev_org/foundation/support/tests/test_new.py"]) == []
