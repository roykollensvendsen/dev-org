"""One plan picks the lint, types and gates for CI's module job and for ``dev-org check`` (issue #5864)."""

from __future__ import annotations

import io
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from dev_org.core.delivery.checks.module_tests import CHANGED_FILES_ENV, plan
from dev_org.entries.commands import check
from dev_org.entries.commands.check import check_plan

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"
ONE_FILE = "src/dev_org/core/delivery/checks/import_reach.py"
CONTRACT_FILE = "src/dev_org/adapters/agents/protocol.py"
WHOLE = ["uv run ruff check .", "uv run ruff format --check .", "uv run mypy src", check.CONTRACT_GATE]


def _ci_gates(paths: list[str]) -> list[str]:
    """The gates CI's module job runs: the changes job's outputs, printed as lines by the plan's runner."""
    listed = subprocess.run(
        [sys.executable, "scripts/ci_changes.py", "pull_request"],
        input="\n".join(paths),
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout
    outputs = dict(line.split("=", 1) for line in listed.splitlines())
    env = {f"PLANNED_{key.upper()}": outputs[key] for key in check_plan.PLAN_KEYS}
    printed = io.StringIO()
    with redirect_stdout(printed):
        check_plan.main(env)
    return printed.getvalue().splitlines()


def _local_gates(paths: list[str], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The gates ``dev-org check`` runs for a delivery that changed these files."""
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv(CHANGED_FILES_ENV, " ".join(paths))
    return check.fast_gates()


def test_a_one_file_change_lints_it_and_types_it_with_its_direct_importers() -> None:
    chosen = plan([ONE_FILE], "pull_request", ROOT)
    assert chosen["lint"] == ONE_FILE
    assert ONE_FILE in chosen["typed"].split()
    assert "src/dev_org/core/delivery/steps/delivery/local_tests.py" in chosen["typed"].split()
    assert "contract" in chosen["gates"].split()


def test_the_types_leave_out_a_test_file_the_type_checker_is_told_to_skip() -> None:
    # mypy checks a file named on its command line even where its exclude says skip (issue #6115).
    typed = plan(["src/dev_org/core/observe/views/views/log_view.py"], "pull_request", ROOT)["typed"].split()
    assert "src/dev_org/core/observe/views/views/log_view.py" in typed
    assert "src/dev_org/core/observe/log/log/tests/test_log.py" not in typed


def test_the_types_keep_a_test_file_in_a_typed_test_folder() -> None:
    typed = plan(["src/dev_org/core/observe/flow/flow/losses.py"], "pull_request", ROOT)["typed"].split()
    assert any(path.startswith("src/dev_org/core/observe/flow/flow/tests/") for path in typed)


def test_a_contract_change_runs_the_contract_gate() -> None:
    gates = check_plan.planned_gates(plan([CONTRACT_FILE], "pull_request", ROOT))
    assert check.CONTRACT_GATE in gates
    assert f"uv run ruff check {CONTRACT_FILE}" in gates


def test_a_change_to_documents_alone_runs_no_lint_types_or_contract_gate() -> None:
    chosen = plan(["docs/README.md"], "pull_request", ROOT)
    assert check_plan.planned_gates(chosen) == list(check.GENERATOR_GATES)


@pytest.mark.parametrize("settings", [[], ["pyproject.toml"], ["uv.lock", ONE_FILE]])
def test_a_settings_change_or_no_list_runs_every_gate_whole(settings: list[str]) -> None:
    assert check_plan.planned_gates(plan(settings, "pull_request", ROOT)) == [*WHOLE, *check.GENERATOR_GATES]


@pytest.mark.parametrize("paths", [[ONE_FILE], [CONTRACT_FILE], ["pyproject.toml"], ["docs/README.md"]])
def test_ci_and_the_local_check_run_the_same_gates(paths: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert _ci_gates(paths) == _local_gates(paths, monkeypatch)


def test_the_local_check_without_named_files_runs_every_gate_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(CHANGED_FILES_ENV, raising=False)
    assert check.fast_gates() == [*WHOLE, *check.GENERATOR_GATES]


def test_the_workflow_runs_the_plans_gates_and_no_shell_filter_of_its_own() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "uv run python -m dev_org.entries.commands.check.check_plan" in text
    assert "PLANNED_GATES: ${{ needs.changes.outputs.gates }}" in text
    assert 'case "$path" in src/*' not in text
    assert "ruff check $MODULE_FOLDERS" not in text
