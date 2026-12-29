"""A change runs the tests its imports reach where the module rule gives up (issue #5758)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core import import_reach, module_tests

TREE = {
    "src/dev_org/__init__.py": "",
    "src/dev_org/core/__init__.py": "",
    "src/dev_org/core/alone.py": "VALUE = 1\n",
    "src/dev_org/core/shared.py": "from dev_org.core import alone\n",
    "src/dev_org/core/through.py": "from .shared import alone\n",
    "src/dev_org/core/unused.py": "VALUE = 2\n",
    "tests/__init__.py": "",
    "tests/conftest.py": "",
    "tests/helper.py": "from dev_org.core.through import alone\n",
    "tests/test_direct.py": "from dev_org.core.shared import alone\n",
    "tests/test_helped.py": "import helper\n",
    "tests/test_other.py": "from dev_org.core import (\n    unused,\n)\n",
    "tests/test_guard.py": "import ast\n",
    "tests/test_ceiling.py": "from dev_org.core import alone\n",
    "src/dev_org/core/module.toml": '[module]\nname = "dev_org.core"\nguards = ["tests/test_ceiling.py"]\n',
    "pyproject.toml": "",
}
RULE = Path(__file__).parent.parent / "src/dev_org/core/import_reach.py"


def _tree(root: Path) -> Path:
    for path, text in TREE.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def test_a_file_one_test_reaches_chooses_that_test_and_the_guards(tmp_path: Path) -> None:
    chosen = module_tests.chosen_tests(["src/dev_org/core/unused.py"], _tree(tmp_path))
    assert chosen == ("tests/test_ceiling.py", "tests/test_guard.py", "tests/test_other.py")


def test_a_change_reaches_tests_through_other_files(tmp_path: Path) -> None:
    chosen = import_reach.reached_tests(["src/dev_org/core/alone.py"], _tree(tmp_path))
    assert chosen == (
        "tests/test_ceiling.py",
        "tests/test_direct.py",
        "tests/test_guard.py",
        "tests/test_helped.py",
    )


def test_a_changed_test_chooses_itself(tmp_path: Path) -> None:
    chosen = import_reach.reached_tests(["tests/test_other.py"], _tree(tmp_path))
    assert chosen == ("tests/test_guard.py", "tests/test_other.py")


def test_a_choice_of_most_tests_in_a_large_suite_takes_the_whole_suite(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    for number in range(import_reach.WHOLE_FLOOR):
        many = root / f"tests/test_many_{number}.py"
        many.write_text("from dev_org.core import alone\n", encoding="utf-8")
    assert import_reach.reached_tests(["src/dev_org/core/alone.py"], root) == ()
    assert import_reach.reached_tests(["src/dev_org/core/unused.py"], root) == (
        "tests/test_guard.py",
        "tests/test_other.py",
    )


def test_a_change_to_conftest_chooses_the_whole_suite(tmp_path: Path) -> None:
    assert module_tests.chosen_tests(["tests/conftest.py"], _tree(tmp_path)) == ()


def test_files_every_test_can_feel_choose_the_whole_suite(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    for path in ("pyproject.toml", "uv.lock", "README.md", "scripts/tool.py", "src/dev_org/core/gone.py"):
        assert import_reach.reached_tests(["src/dev_org/core/unused.py", path], root) == (), path


def test_a_push_to_main_runs_the_whole_suite(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    outputs = module_tests.classify(["src/dev_org/core/unused.py"], "push", module_tests.read_modules(root))
    assert outputs["code"] == "true"
    assert outputs["tests"] == ""


def test_a_pull_request_plan_runs_the_reached_tests_instead_of_the_groups(tmp_path: Path) -> None:
    outputs = module_tests.plan(["src/dev_org/core/unused.py"], "pull_request", _tree(tmp_path))
    assert outputs["code"] == "false"
    assert outputs["folders"] == "src/dev_org/core/unused.py"
    assert outputs["tests"] == "tests/test_ceiling.py tests/test_guard.py tests/test_other.py"


def test_the_rule_reads_on_the_older_python_ci_starts_with() -> None:
    """CI loads this file with the machine's own Python, before the project is installed."""
    rule = RULE.read_text(encoding="utf-8")
    ast.parse(rule, feature_version=(3, 12))
    assert "dev_org" not in "".join(line for line in rule.splitlines() if line.startswith(("import", "from")))
