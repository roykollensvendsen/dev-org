"""A pull request inside a module also runs the tests that guard its tests (issue #5226).

On 27 December PR #5219 added view tests without recorded times. Its files lay
in the view's folder, so CI ran the view's own tests alone, skipped the two
guards in ``tests/`` that hold them, and main turned red. A module now lists
those guards in its ``module.toml``, and ``scripts/ci_changes.py`` plans them.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import subprocess
import sys
from pathlib import Path

from dev_org.core import module_tests

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "ci_changes.py"
_spec = importlib.util.spec_from_file_location("ci_changes", SCRIPT)  # scripts/ is not a package
assert _spec is not None
assert _spec.loader is not None
_ci_changes = importlib.util.module_from_spec(_spec)
sys.modules["ci_changes"] = _ci_changes  # a dataclass looks its module up by name
_spec.loader.exec_module(_ci_changes)

# The files PR #5219 changed, as GitHub lists them.
PR_5219_FILES = [
    "docs/design/tui-demo/README.md",
    "docs/design/tui-demo/quality-draft.json",
    "docs/design/tui-demo/quality_draft.py",
    "docs/design/tui-demo/shots/quality/draft-decoupling-dev-org.svg",
    "docs/design/tui-demo/shots/quality/draft-decoupling-rust-trial.svg",
    "src/dev_org/tui/tests/test_quality_draft_decoupling.py",
]
VIEW_GUARDS = (
    "src/dev_org/core/delivery/tests/test_durations_cover_the_suite.py",
    "tests/test_tui_suite_time.py",
)


def test_pr_5219_plans_the_two_guards_of_the_views_tests() -> None:
    plan = _ci_changes.classify(PR_5219_FILES, "pull_request", _ci_changes.read_modules())
    assert plan["code"] == "false"
    assert set(VIEW_GUARDS) <= set(plan["tests"].split())


def test_the_view_lists_its_guards() -> None:
    view = next(module for module in _ci_changes.read_modules() if module.name == "dev_org.tui")
    assert view.guards == VIEW_GUARDS


def test_a_plan_without_a_listed_guard_is_refused_with_its_name() -> None:
    modules = _ci_changes.read_modules()
    plan = _ci_changes.classify(PR_5219_FILES, "pull_request", modules)
    plan["tests"] = " ".join(test for test in plan["tests"].split() if test != VIEW_GUARDS[1])
    assert _ci_changes.missing_guards(plan, modules) == [
        f"dev_org.tui: guard {VIEW_GUARDS[1]} is missing from the plan"
    ]


def test_a_guard_whose_file_is_gone_is_refused_with_its_name() -> None:
    gone = "tests/test_no_such_guard.py"
    modules = [
        dataclasses.replace(module, guards=(gone,)) if module.name == "dev_org.tui" else module
        for module in _ci_changes.read_modules()
    ]
    plan = _ci_changes.classify(PR_5219_FILES, "pull_request", modules)
    assert _ci_changes.missing_guards(plan, modules) == [
        f"dev_org.tui: guard {gone} is missing from the plan"
    ]


def test_commit_e916069c4_picks_the_shared_tmux_window_names_test() -> None:
    # PR #6210 (issue #6193) changed the tmux module; a shared test importing it broke unseen (issue #6227).
    files = [
        "src/dev_org/core/tmux/AGENTS.md",
        "src/dev_org/core/tmux/__init__.py",
        "src/dev_org/core/tmux/frame.py",
        "src/dev_org/core/tmux/own.py",
        "src/dev_org/core/tmux/tests/test_tmux_role_window.py",
    ]
    run = subprocess.run(
        [sys.executable, str(SCRIPT), "pull_request"],
        input="\n".join(files),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "code=false" in run.stdout.splitlines()
    tests = next(line for line in run.stdout.splitlines() if line.startswith("tests="))
    assert "tests/test_tmux_window_names.py" in tests.removeprefix("tests=").split()


def test_a_shared_test_importing_a_changed_module_is_picked(tmp_path: Path) -> None:
    module = tmp_path / "src" / "dev_org" / "widget"
    (module / "tests").mkdir(parents=True)
    (module / "module.toml").write_text('[module]\nname = "dev_org.widget"\n', encoding="utf-8")
    (module / "__init__.py").write_text("", encoding="utf-8")
    (module / "part.py").write_text("VALUE = 1\n", encoding="utf-8")
    (module / "tests" / "test_part.py").write_text("def test_it() -> None: ...\n", encoding="utf-8")
    shared = tmp_path / "tests"
    shared.mkdir()
    (shared / "test_uses_widget.py").write_text("from dev_org.widget.part import VALUE\n", encoding="utf-8")
    (shared / "test_unrelated.py").write_text("import dev_org.other\n", encoding="utf-8")
    chosen = module_tests.chosen_tests(["src/dev_org/widget/part.py"], tmp_path)
    assert chosen == ("src/dev_org/widget/tests", "tests/test_uses_widget.py")


def test_the_script_prints_the_guards_for_pr_5219() -> None:
    run = subprocess.run(
        [sys.executable, str(SCRIPT), "pull_request"],
        input="\n".join(PR_5219_FILES),
        capture_output=True,
        text=True,
        check=True,
    )
    tests = next(line for line in run.stdout.splitlines() if line.startswith("tests="))
    assert set(VIEW_GUARDS) <= set(tests.removeprefix("tests=").split())
