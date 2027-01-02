"""A pull request runs the tests of the modules it touches and of those that use them (issue #2951).

ADR-DEV-036 says CI runs what a change touched. Each ``module.toml`` names the
modules it uses and may name its tests. ``scripts/ci_changes.py`` turns the
changed files into the tests to run, or into the whole suite when a file lies
outside every module or an affected module names no tests.
"""

from __future__ import annotations

import ast
import importlib.util
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "ci_changes.py"
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()
_spec = importlib.util.spec_from_file_location("ci_changes", SCRIPT)  # scripts/ is not a package
assert _spec is not None
assert _spec.loader is not None
_ci_changes = importlib.util.module_from_spec(_spec)
sys.modules["ci_changes"] = _ci_changes  # a dataclass looks its module up by name
_spec.loader.exec_module(_ci_changes)

VIEW_FILES = ["src/dev_org/entries/tui/app.py", "src/dev_org/entries/tui/tests/test_top_snapshots.py"]
# The view's own tests and, between them in sorted order, its guards (issue #5226).
VIEW_TESTS = (
    "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py src/dev_org/entries/tui/tests"
    " src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py tests/test_tui_suite_time.py"
)
STATE_FILE = "src/dev_org/foundation/state/store.py"
WHOLE_SUITE = {"code": "true", "docs": "false", "folders": "", "tests": ""}
DECLARED = _ci_changes.read_modules()
#: The layer folders of ADR-DEV-047; a folder right inside one is a domain folder.
LAYER_FOLDERS = ("foundation", "model", "adapters", "core", "service", "entries")
#: The state's store file in the made-up checkout of the ``modules`` fixture.
SAMPLE_STATE_FILE = "src/dev_org/state/store.py"


def _is_domain(module: Any) -> bool:
    """Whether a module is a domain folder such as ``src/dev_org/entries/commands``, which names no tests."""
    parts = Path(module.folder).parts
    return len(parts) == len(("src", "dev_org", "layer", "domain")) and parts[2] in LAYER_FOLDERS


def _classify(*paths: str, event: str = "pull_request", modules: list[Any] | None = None) -> dict[str, str]:
    outputs: dict[str, str] = _ci_changes.classify(paths, event, DECLARED if modules is None else modules)
    return outputs


def _job(key: str) -> str:
    match = re.search(rf"^  {key}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert match, f"no `{key}` job in the workflow"
    return match.group(1)


def _module(root: Path, folder: str, uses: list[str], tests: list[str]) -> None:
    """Write one declaration below a made-up checkout."""
    home = root / "src" / "dev_org" / folder
    home.mkdir(parents=True)
    name = "dev_org." + folder.replace("/", ".")
    (home / "module.toml").write_text(f'[module]\nname = "{name}"\nuses = {uses}\ntests = {tests}\n')


@pytest.fixture
def modules(tmp_path: Path) -> list[Any]:
    """Five modules: `log` uses `state`, `report` uses `log` by contract, `log/deep` is a part of `log`."""
    _module(tmp_path, "state", [], ["tests/test_state.py"])
    _module(tmp_path, "log", ["dev_org.state.forms"], ["src/dev_org/core/log/tests/test_log.py"])
    _module(tmp_path, "log/deep", [], ["tests/test_deep.py"])
    _module(tmp_path, "report", ["dev_org.log:journal@1"], ["src/dev_org/core/report/tests/test_report.py"])
    _module(tmp_path, "tui", [], ["src/dev_org/tui/tests"])
    declared: list[Any] = _ci_changes.read_modules(tmp_path)
    return declared


def test_each_change_runs_its_modules_and_their_users_or_everything() -> None:
    """The repository's own declarations, with a test named for each module that names none yet.

    A domain folder's declaration lists uses for the folder guard only, so it is given no test.
    """
    named = [
        module
        if module.tests or _is_domain(module)
        else _ci_changes.Module(module.name, module.folder, module.uses, (module.name,))
        for module in DECLARED
    ]
    view = _classify(*VIEW_FILES, modules=named)
    assert view == {
        "code": "false",
        "docs": "false",
        "folders": "src/dev_org/entries/tui",
        "tests": VIEW_TESTS,
    }

    state = _classify(STATE_FILE, modules=named)
    users = {
        module.name: set(module.tests)
        for module in named
        if any(use.startswith("dev_org.foundation.state") for use in module.uses)
    }
    assert {"dev_org.adapters.gateway", "dev_org.foundation.policy", "dev_org.entries.tui"} <= set(users)
    chosen = set(state["tests"].split())
    assert state["code"] == "false"
    assert "src/dev_org/foundation/state/tests/test_store_contract.py" in chosen
    for name, tests in users.items():
        assert tests <= chosen, name
    # core.tmux reaches the state only through core.log; core.comments never does.
    by_name = {module.name: set(module.tests) for module in named}
    assert by_name["dev_org.core.run.sessions.tmux"] <= chosen
    assert not by_name["dev_org.core.merge.gate.comments"] & chosen

    assert _classify("src/dev_org/service/loop/service.py", modules=named) == WHOLE_SUITE


def test_a_module_used_through_others_runs_all_their_tests(modules: list[Any]) -> None:
    result = _classify(SAMPLE_STATE_FILE, modules=modules)
    assert (
        result["tests"]
        == "src/dev_org/core/log/tests/test_log.py src/dev_org/core/report/tests/test_report.py tests/test_state.py"
    )
    assert result["folders"] == "src/dev_org/log src/dev_org/report src/dev_org/state"


def test_a_part_of_a_module_runs_the_tests_of_the_whole_and_its_users(modules: list[Any]) -> None:
    result = _classify("src/dev_org/log/deep/x.py", modules=modules)
    assert (
        result["tests"]
        == "src/dev_org/core/log/tests/test_log.py src/dev_org/core/report/tests/test_report.py tests/test_deep.py"
    )


def test_a_module_and_its_named_test_changed_together_run_its_own_and_its_users_tests(
    modules: list[Any],
) -> None:
    result = _classify("src/dev_org/log/x.py", "src/dev_org/core/log/tests/test_log.py", modules=modules)
    assert result == {
        "code": "false",
        "docs": "false",
        "folders": "src/dev_org/log src/dev_org/report",
        "tests": "src/dev_org/core/log/tests/test_log.py src/dev_org/core/report/tests/test_report.py",
    }


@pytest.mark.parametrize("changed", ["tests/shared/test_a.py", "tests/shared/deep/test_b.py"])
def test_a_changed_test_in_a_named_folder_touches_every_module_that_names_it(
    tmp_path: Path, changed: str
) -> None:
    _module(tmp_path, "one", [], ["tests/shared"])
    _module(tmp_path, "two", [], ["tests/shared", "tests/test_two.py"])
    _module(tmp_path, "user", ["dev_org.two"], ["tests/test_user.py"])
    _module(tmp_path, "apart", [], ["tests/test_apart.py"])
    declared = _ci_changes.read_modules(tmp_path)
    result = _classify(changed, modules=declared)
    assert result["folders"] == "src/dev_org/one src/dev_org/two src/dev_org/user"
    assert result["tests"] == "tests/shared tests/test_two.py tests/test_user.py"


def test_a_changed_test_inside_one_module_also_touches_another_that_names_it(tmp_path: Path) -> None:
    inside = "src/dev_org/one/tests/test_a.py"
    _module(tmp_path, "one", [], ["src/dev_org/one/tests"])
    _module(tmp_path, "two", [], [inside, "tests/test_two.py"])
    result = _classify(inside, modules=_ci_changes.read_modules(tmp_path))
    assert result["folders"] == "src/dev_org/one src/dev_org/two"


def test_an_unnamed_test_or_a_push_to_main_still_runs_the_whole_suite(modules: list[Any]) -> None:
    """A name that only begins like a named test is not that test."""
    named = ["src/dev_org/log/x.py", "src/dev_org/core/log/tests/test_log.py"]
    for unnamed in (
        "tests/test_nobody.py",
        "src/dev_org/core/log/tests/test_log.pyi",
        "tests/test_log_more.py",
    ):
        assert _classify(unnamed, modules=modules) == WHOLE_SUITE
        assert _classify(*named, unnamed, modules=modules) == WHOLE_SUITE
    assert _classify(*named, event="push", modules=modules) == WHOLE_SUITE


def test_a_pull_request_in_the_view_runs_only_its_tests_today() -> None:
    assert _classify(*VIEW_FILES, "README.md") == {
        "code": "false",
        "docs": "true",
        "folders": "src/dev_org/entries/tui",
        "tests": VIEW_TESTS,
    }


@pytest.mark.parametrize(
    "other",
    [
        "src/dev_org/service/loop/service.py",
        "src/dev_org/tuikit.py",
        "tests/test_x.py",
        "pyproject.toml",
        "scripts/ci_groups.py",
        ".github/workflows/checks.yml",
        "src/dev_org/entries/tui/module.toml",
    ],
)
def test_code_outside_every_module_or_a_changed_declaration_runs_the_whole_suite(other: str) -> None:
    assert _classify(*VIEW_FILES, other) == WHOLE_SUITE


def test_an_affected_module_without_named_tests_runs_the_whole_suite(tmp_path: Path) -> None:
    _module(tmp_path, "state", [], ["tests/test_state.py"])
    _module(tmp_path, "log", ["dev_org.state"], [])
    declared = _ci_changes.read_modules(tmp_path)
    assert _classify("src/dev_org/log/x.py", modules=declared) == WHOLE_SUITE
    assert _classify(SAMPLE_STATE_FILE, modules=declared) == WHOLE_SUITE


def test_every_push_to_main_runs_the_whole_suite(modules: list[Any]) -> None:
    assert _classify(*VIEW_FILES, event="push", modules=modules) == WHOLE_SUITE
    for job in ("groups", "checks"):
        assert "github.event_name == 'push'" in _job(job), job


def test_a_change_to_documents_alone_runs_neither_groups_nor_module_tests() -> None:
    assert _classify("README.md") == {"code": "false", "docs": "true", "folders": "", "tests": ""}


def test_every_named_test_exists() -> None:
    for module in DECLARED:
        for test in module.tests:
            assert (ROOT / test).exists(), f"{module.name} names {test}"


def test_every_declaration_in_the_source_is_read() -> None:
    names = {
        tomllib.loads(file.read_text())["module"]["name"] for file in (ROOT / "src").rglob("module.toml")
    }
    assert {module.name for module in DECLARED} == names


def test_the_workflow_runs_the_chosen_tests_and_waits_on_them() -> None:
    changes = _job("changes")
    for name in ("folders", "tests"):
        assert f"{name}: ${{{{ steps.changed.outputs.{name} }}}}" in changes
    assert 'python scripts/ci_changes.py "${{ github.event_name }}"' in changes
    # A file moved out of an undeclared place must count at its old path, and
    # each file's status tells an added module from an edit (issue #6883).
    assert "git diff --name-status --no-renames" in changes

    job = _job("module-tests")
    assert "if: needs.changes.outputs.tests != ''" in job
    assert "MODULE_TESTS: ${{ needs.changes.outputs.tests }}" in job
    assert "uv run pytest -q -p no:cacheprovider -n 4 $MODULE_TESTS" in job
    # The stored records' tests need the database, or they fail under CI.
    assert "DEVORG_TEST_PG_DSN" in job

    final = _job("checks-final")
    for refusal in ("module-tests.result == 'failure'", "module-tests.result == 'cancelled'"):
        assert f"needs.{refusal}" in final
    assert "needs.changes.result != 'success'" in final


def test_the_rule_reads_on_the_older_python_ci_starts_with() -> None:
    """The job that sorts the files installs nothing, so the machine's own Python loads the rule."""
    rule = (ROOT / "src/dev_org/core/delivery/checks/module_tests.py").read_text()
    tree = ast.parse(rule, feature_version=(3, 12))
    # Only an import statement runs at load time; a module name passed to
    # importlib inside a function is tried, and the path is the fallback.
    imported = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    imported += [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not [name for name in imported if name.startswith("dev_org")]


def test_the_script_prints_the_jobs_outputs() -> None:
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "pull_request"],
        input="src/dev_org/entries/tui/app.py\nREADME.md\n",
        capture_output=True,
        text=True,
        check=True,
    )
    lines = done.stdout.splitlines()
    assert lines[:3] == ["code=false", "docs=true", "folders=src/dev_org/entries/tui"]
    # The view's tests, with the tests one import step away (issue #6259).
    assert set(VIEW_TESTS.split()) <= set(lines[3].removeprefix("tests=").split())
    # The gates come after the tests, from the same plan (issue #5864).
    assert [line.partition("=")[0] for line in lines[4:]] == ["lint", "typed", "gates"]
    assert "lint=src/dev_org/entries/tui/app.py" in lines
