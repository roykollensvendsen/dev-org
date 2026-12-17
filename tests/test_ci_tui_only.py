"""A pull request that touches only the terminal view runs only its tests (issue #1030).

ADR-DEV-036 says CI runs what a change touched. The terminal view is a leaf
module, so a pull request that changes code only inside its folder runs that
folder's own tests and the documentation tests, while any other change, a
workflow change, and every push to main still run the full groups.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "ci_changes.py"
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()
_spec = importlib.util.spec_from_file_location("ci_changes", SCRIPT)  # scripts/ is not a package
assert _spec is not None
assert _spec.loader is not None
_ci_changes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ci_changes)

VIEW_FILES = ["src/dev_org/tui/top.py", "src/dev_org/tui/tests/test_top_snapshots.py"]


def _job(key: str) -> str:
    match = re.search(rf"^  {key}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert match, f"no `{key}` job in the workflow"
    return match.group(1)


def test_a_pull_request_inside_the_view_takes_the_narrow_path() -> None:
    assert _ci_changes.classify(VIEW_FILES, "pull_request") == {"code": False, "docs": False, "tui": True}


def test_the_narrow_path_runs_the_views_tests_beside_the_document_tests() -> None:
    final = _job("checks-final")
    assert "name: checks (3.14)" in final
    assert "if: always()" in final
    step = final.split("The terminal view's own checks and tests pass", 1)[1]
    assert "if: needs.changes.outputs.tui == 'true'" in step
    assert "src/dev_org/tui" in step
    assert "tests/test_tui_owns_its_folder.py" in step
    assert "tests/test_documentation.py" in final
    # The groups skip on that path because `code` is false, as for documents.
    assert "if: needs.changes.outputs.code == 'true' || github.event_name == 'push'" in _job("checks")


def test_the_changes_job_hands_the_narrow_answer_on() -> None:
    changes = _job("changes")
    assert "tui: ${{ steps.changed.outputs.tui }}" in changes
    assert 'python scripts/ci_changes.py "${{ github.event_name }}"' in changes


def test_any_other_pull_request_runs_the_full_groups() -> None:
    for other in ("src/dev_org/core/flow.py", "tests/test_x.py", "pyproject.toml", "scripts/ci_groups.py"):
        assert _ci_changes.classify([*VIEW_FILES, other], "pull_request")["code"] is True, other
        assert _ci_changes.classify([*VIEW_FILES, other], "pull_request")["tui"] is False, other


def test_a_change_to_the_workflow_runs_the_full_groups() -> None:
    result = _ci_changes.classify([*VIEW_FILES, ".github/workflows/checks.yml"], "pull_request")
    assert result == {"code": True, "docs": False, "tui": False}


def test_a_folder_that_only_shares_the_prefix_is_not_the_view() -> None:
    result = _ci_changes.classify(["src/dev_org/tuikit.py"], "pull_request")
    assert result == {"code": True, "docs": False, "tui": False}


def test_every_push_to_main_runs_the_full_groups() -> None:
    assert _ci_changes.classify(VIEW_FILES, "push") == {"code": True, "docs": False, "tui": False}
    for job in ("groups", "checks"):
        assert "github.event_name == 'push'" in _job(job), job


def test_the_script_prints_the_jobs_outputs() -> None:
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "pull_request"],
        input="src/dev_org/tui/top.py\nREADME.md\n",
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.splitlines() == ["code=false", "docs=true", "tui=true"]
