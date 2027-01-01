"""A change runs the tests its imports reach where the module rule gives up (issue #5758)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core.delivery.checks import import_reach, module_tests

TREE = {
    "src/dev_org/__init__.py": "",
    "src/dev_org/core/__init__.py": "",
    "src/dev_org/core/alone.py": "VALUE = 1\n",
    "src/dev_org/core/shared.py": "from dev_org.core import alone\n",
    "src/dev_org/core/through.py": "from .shared import alone\n",
    "src/dev_org/core/unused.py": "VALUE = 2\n",
    "tests/__init__.py": "",
    "conftest.py": "",
    "tests/helper.py": "from dev_org.core.through import alone\n",
    "tests/test_direct.py": "from dev_org.core.shared import alone\n",
    "tests/test_helped.py": "import helper\n",
    "tests/test_other.py": "from dev_org.core import (\n    unused,\n)\n",
    "tests/test_guard.py": "import ast\n",
    "tests/test_ceiling.py": "from dev_org.core import alone\n",
    "src/dev_org/core/module.toml": '[module]\nname = "dev_org.core"\nguards = ["tests/test_ceiling.py"]\n',
    "pyproject.toml": "",
}
RULE = Path(__file__).parent.parent / "src/dev_org/core/delivery/checks/import_reach.py"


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
    assert module_tests.chosen_tests(["conftest.py"], _tree(tmp_path)) == ()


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


def _wide(root: Path) -> Path:
    """The tree with enough tests that reach `alone` only through `shared` to make its reach most tests."""
    for number in range(import_reach.WHOLE_FLOOR):
        many = root / f"tests/test_many_{number}.py"
        many.write_text("from dev_org.core import shared\n", encoding="utf-8")
    (root / "tests/test_store_contract.py").write_text("from dev_org.core import unused\n", encoding="utf-8")
    return root


def test_a_core_change_reaching_most_tests_runs_one_hop_of_them(tmp_path: Path) -> None:
    """Issue #6002: the tests that import the change themselves, the free ones and the contract tests."""
    root = _wide(_tree(tmp_path))
    assert import_reach.reached_tests(["src/dev_org/core/alone.py"], root) == ()
    assert import_reach.direct_choice(["src/dev_org/core/alone.py"], root) == (
        "tests/test_ceiling.py",
        "tests/test_guard.py",
        "tests/test_store_contract.py",
    )
    # The tests that import `shared`, one step from `alone`, make it most of the suite (issue #6259).
    outputs = module_tests.plan(["src/dev_org/core/alone.py"], "pull_request", root)
    assert outputs["code"] == "true"
    assert outputs["tests"] == ""


def test_a_changed_test_runs_itself_in_the_one_hop_choice(tmp_path: Path) -> None:
    root = _wide(_tree(tmp_path))
    chosen = import_reach.direct_choice(["src/dev_org/core/alone.py", "tests/test_many_3.py"], root)
    assert "tests/test_many_3.py" in chosen
    assert "tests/test_many_4.py" not in chosen


def test_a_one_hop_choice_still_most_of_the_suite_runs_the_groups(tmp_path: Path) -> None:
    root = _wide(_tree(tmp_path))
    assert import_reach.direct_choice(["src/dev_org/core/shared.py"], root) == ()
    assert module_tests.plan(["src/dev_org/core/shared.py"], "pull_request", root)["code"] == "true"


def test_a_broad_change_still_runs_the_groups(tmp_path: Path) -> None:
    root = _wide(_tree(tmp_path))
    (root / "conftest.py").write_text("", encoding="utf-8")
    for broad in ("pyproject.toml", "uv.lock", "tests/conftest.py", "conftest.py"):
        changed = ["src/dev_org/core/alone.py", broad]
        assert import_reach.direct_choice(changed, root) == (), broad
        outputs = module_tests.plan(changed, "pull_request", root)
        assert outputs["code"] == "true", broad
        assert outputs["tests"] == "", broad


def test_a_small_change_keeps_its_whole_reach(tmp_path: Path) -> None:
    root = _wide(_tree(tmp_path))
    outputs = module_tests.plan(["src/dev_org/core/unused.py"], "pull_request", root)
    assert outputs["code"] == "false"
    assert (
        outputs["tests"]
        == "tests/test_ceiling.py tests/test_guard.py tests/test_other.py tests/test_store_contract.py"
    )


def test_a_core_change_on_main_runs_the_whole_suite(tmp_path: Path) -> None:
    root = _wide(_tree(tmp_path))
    outputs = module_tests.plan(["src/dev_org/core/alone.py"], "push", root)
    assert outputs["code"] == "true"
    assert outputs["tests"] == ""


def test_a_file_in_no_module_runs_the_nearest_tests_folder(tmp_path: Path) -> None:
    """A module's own tests may lie in its `tests/` folder rather than the shared one."""
    root = _wide(_tree(tmp_path))
    (root / "src/dev_org/core/module.toml").unlink()
    own = root / "src/dev_org/core/tests/test_own.py"
    own.parent.mkdir()
    own.write_text("from dev_org.core import unused\n", encoding="utf-8")
    outputs = module_tests.plan(["src/dev_org/core/unused.py"], "pull_request", root)
    assert outputs["code"] == "false"
    assert "src/dev_org/core/tests" in outputs["tests"].split()
    assert "src/dev_org/core/tests/test_own.py" not in outputs["tests"].split()


def test_a_test_in_a_module_folder_that_imports_nothing_always_runs(tmp_path: Path) -> None:
    root = _wide(_tree(tmp_path))
    free = root / "src/dev_org/core/tests/test_text.py"
    free.parent.mkdir()
    free.write_text("import ast\n", encoding="utf-8")
    assert "src/dev_org/core/tests/test_text.py" in import_reach.direct_choice(
        ["src/dev_org/core/alone.py"], root
    )


def test_a_document_beside_a_core_change_keeps_the_one_hop_choice(tmp_path: Path) -> None:
    """The reading tests run on every change that skips the groups, so a document adds none of its own."""
    root = _wide(_tree(tmp_path))
    chosen = import_reach.direct_choice(["src/dev_org/core/alone.py", "docs/notes.md"], root)
    assert chosen == ("tests/test_ceiling.py", "tests/test_guard.py", "tests/test_store_contract.py")


def test_a_workflow_script_or_gone_file_beside_a_core_change_runs_the_groups(tmp_path: Path) -> None:
    root = _wide(_tree(tmp_path))
    for broad in (".github/workflows/checks.yml", "scripts/tool.py", "src/dev_org/core/gone.py"):
        assert import_reach.direct_choice(["src/dev_org/core/alone.py", broad], root) == (), broad


def test_a_source_file_named_like_a_test_is_not_a_test(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "src/dev_org/core/test_planner.py").write_text(
        "from dev_org.core import alone\n", encoding="utf-8"
    )
    assert "src/dev_org/core/test_planner.py" not in import_reach.reached_tests(
        ["src/dev_org/core/alone.py"], root
    )


ROOT = Path(__file__).parent.parent


def test_a_new_shared_test_runs_the_guards_that_read_the_shared_folder(tmp_path: Path) -> None:
    """A guard that keeps moved tests out of `tests/` reads that folder by path, not by import (issue #6259)."""
    root = _tree(tmp_path)
    guards = root / "src/dev_org/core/tests"
    guards.mkdir()
    (guards / "test_place.py").write_text(
        'BACK = [f"tests/{name}" for name in ("test_old.py",)]\n', encoding="utf-8"
    )
    (guards / "test_listing.py").write_text('import ast\nSHARED = ROOT / "tests"\n', encoding="utf-8")
    (guards / "test_elsewhere.py").write_text(
        'from dev_org.core import unused\nOWN = HERE / "tests"\n', encoding="utf-8"
    )
    (root / "tests/test_new.py").write_text("from dev_org.core import alone\n", encoding="utf-8")
    chosen = module_tests.chosen_tests(["tests/test_new.py"], root)
    assert "src/dev_org/core/tests/test_place.py" in chosen
    assert "src/dev_org/core/tests/test_listing.py" in chosen
    assert "src/dev_org/core/tests/test_elsewhere.py" not in chosen


def _modules(root: Path) -> Path:
    """A module `low` with its own tests, used by `high`, and a shared test that imports only `high`."""
    files = {
        "src/dev_org/__init__.py": "",
        "src/dev_org/low/__init__.py": "from dev_org.low.part import VALUE\n",
        "src/dev_org/low/part.py": "VALUE = 1\n",
        "src/dev_org/low/module.toml": '[module]\nname = "dev_org.low"\n',
        "src/dev_org/low/tests/test_low.py": "from dev_org.low import VALUE\n",
        "src/dev_org/high.py": "from dev_org.low import VALUE\n",
        "src/dev_org/other.py": "VALUE = 2\n",
        "tests/test_high.py": "from dev_org import high\n",
        "tests/test_far.py": "from dev_org import other\n",
        "pyproject.toml": "",
    }
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def test_a_module_change_runs_the_tests_of_a_module_importing_it(tmp_path: Path) -> None:
    """The module rule chose only `low`'s own tests; a shared test reaches it through `high` (issue #6259)."""
    root = _modules(tmp_path)
    outputs = module_tests.plan(["src/dev_org/low/__init__.py"], "pull_request", root)
    assert outputs["code"] == "false"
    assert outputs["tests"].split() == ["src/dev_org/low/tests", "tests/test_high.py"]


def test_the_tmux_change_of_31_12_runs_the_window_names_test() -> None:
    """PR #6210 changed the tmux module; its checks missed this test, and main went red at 02.45 UTC."""
    changed = [
        "src/dev_org/core/run/sessions/tmux/AGENTS.md",
        "src/dev_org/core/run/sessions/tmux/__init__.py",
        "src/dev_org/core/run/sessions/tmux/frame.py",
        "src/dev_org/core/run/sessions/tmux/own.py",
        "src/dev_org/core/run/sessions/tmux/tests/test_tmux_role_window.py",
        "src/dev_org/core/observe/views/views/tests/test_tmux_own_marks.py",
    ]
    outputs = module_tests.plan(changed, "pull_request", ROOT)
    assert outputs["code"] == "false"
    assert "tests/test_tmux_window_names.py" in outputs["tests"].split()


def test_the_new_shared_test_of_31_12_runs_the_moved_log_tests_guard() -> None:
    """A new shared test took a moved log test's name, and main went red at 04.29 UTC; PR #6258 renamed it."""
    changed = ["src/dev_org/entries/commands/deliver/__init__.py", "tests/test_deliver_refusals_logged.py"]
    chosen = import_reach.with_near(["tests/test_deliver_refusals_logged.py"], changed, ROOT)
    # The tree has grown since, so the choice may now be the whole suite, which runs the guard too.
    assert chosen == () or "src/dev_org/core/observe/log/log/tests/test_log_tests_place.py" in chosen
    alone = import_reach.with_near(changed[1:], changed[1:], ROOT)
    assert "src/dev_org/core/observe/log/log/tests/test_log_tests_place.py" in alone


def test_the_pr_body_change_of_31_12_runs_the_mutation_list_guard() -> None:
    """Commit a90a2d0ad changed a file the mutation list names; its checks missed the guard, and main went red."""
    changed = [
        "src/dev_org/core/delivery/steps/delivery/AGENTS.md",
        "src/dev_org/core/delivery/steps/delivery/open_issue_words.py",
        "src/dev_org/core/delivery/steps/delivery/pr_body.py",
    ]
    outputs = module_tests.plan(changed, "pull_request", ROOT)
    # A choice of the whole suite runs the guard too.
    assert outputs["code"] == "true" or "tests/test_rules_have_evidence.py" in outputs["tests"].split()
    alone = import_reach.with_near(changed[1:2], changed, ROOT)
    assert "tests/test_rules_have_evidence.py" in alone


#: The shared test folder, read whole by the table's guard below.
SHARED = ROOT / "tests"

READERS = """[readers]
"tests/test_records.py" = ["decisions/"]
"tests/test_one_page.py" = ["docs/guide.md"]
"""


def _readers_tree(root: Path, table: str = READERS) -> Path:
    files = {
        import_reach.READERS_TABLE: table,
        "tests/test_records.py": 'RECORDS = ROOT / "decisions"\n',
        "tests/test_one_page.py": 'PAGE = "docs/guide.md"\n',
        "tests/test_skills.py": 'SKILLS = ROOT / "skills"\n',
    }
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def test_a_changed_file_runs_the_tests_the_table_says_read_its_path(tmp_path: Path) -> None:
    root = _readers_tree(tmp_path)
    assert import_reach.path_readers(["decisions/ADR-1.md"], root) == ("tests/test_records.py",)
    assert import_reach.path_readers(["docs/guide.md", "docs/other.md"], root) == ("tests/test_one_page.py",)
    assert import_reach.path_readers(["docs/other.md", "README.md"], root) == ()


def test_a_test_naming_a_watched_path_without_a_line_in_the_table_is_refused(tmp_path: Path) -> None:
    root = _readers_tree(tmp_path)
    assert import_reach.undeclared_readers(root) == {"tests/test_skills.py": ("skills/",)}
    covered = _readers_tree(tmp_path, READERS + '"tests/test_skills.py" = ["skills/"]\n')
    assert import_reach.undeclared_readers(covered) == {}


def test_a_test_joining_a_source_folder_without_a_line_in_the_table_is_refused(tmp_path: Path) -> None:
    """Issue #6417: `ROOT / "src" / "dev_org" / "door"` reads a folder no import shows."""
    root = _readers_tree(tmp_path, READERS + '"tests/test_skills.py" = ["skills/"]\n')
    (root / "src/dev_org/door").mkdir(parents=True)
    (root / "src/dev_org/door/module.toml").write_text("", encoding="utf-8")
    guide = (
        'FOLDER = ROOT / "src" / "dev_org" / "door"\nTOML = ROOT / "src" / "dev_org/door" / "module.toml"\n'
    )
    (root / "tests/test_door_guide.py").write_text(guide, encoding="utf-8")
    made_up = (
        'TREE = tmp_root / "src" / "dev_org" / "door"\nCODE = ROOT / "src" / "dev_org" / "door" / "a.py"\n'
    )
    (root / "tests/test_made_up.py").write_text(made_up, encoding="utf-8")
    expected = ("src/dev_org/door/", "src/dev_org/door/module.toml")
    assert import_reach.undeclared_readers(root) == {"tests/test_door_guide.py": expected}
    (root / import_reach.READERS_TABLE).write_text(
        READERS
        + '"tests/test_skills.py" = ["skills/"]\n"tests/test_door_guide.py" = ["src/dev_org/door/"]\n',
        encoding="utf-8",
    )
    assert import_reach.undeclared_readers(root) == {}


def test_the_gateway_file_change_of_31_12_runs_both_gateway_folder_guards() -> None:
    """PR #6386 added a gateway file; its checks missed the two tests listing that folder, and main went red."""
    changed = [
        "src/dev_org/adapters/gateway/AGENTS.md",
        "src/dev_org/adapters/gateway/github/__init__.py",
        "src/dev_org/adapters/gateway/github_ci_handback.py",
        "src/dev_org/adapters/gateway/once_claims.py",
        "src/dev_org/adapters/gateway/tests/test_github_ci_handback.py",
    ]
    guards = {"tests/test_gateway_guide.py", "tests/test_gateway_jobs_note.py"}
    assert guards <= set(import_reach.path_readers(changed, ROOT))
    outputs = module_tests.plan(changed, "pull_request", ROOT)
    assert outputs["code"] == "false"
    assert guards <= set(outputs["tests"].split())


def test_every_shared_test_that_reads_a_watched_path_stands_in_the_table() -> None:
    assert SHARED.is_dir()
    rows = import_reach.missing_rows(ROOT)
    assert not rows, rows


def test_a_missing_reader_is_named_as_the_row_to_add(tmp_path: Path) -> None:
    """Issue #6612: the failure tells the delivery the exact row, so a one-line fix is its next step."""
    root = _readers_tree(tmp_path, READERS + '"tests/test_skills.py" = ["decisions/"]\n')
    (root / "tests/test_pages.py").write_text('PAGES = ROOT / "docs"\nSKILLS = ROOT / "skills"\n')
    rows = import_reach.missing_rows(root)
    assert rows.startswith(
        f"Next step: add or replace these rows under [readers] in {import_reach.READERS_TABLE}"
    )
    assert '"tests/test_pages.py" = ["docs/", "skills/"]' in rows.splitlines()
    assert '"tests/test_skills.py" = ["decisions/", "skills/"]' in rows.splitlines()
    assert import_reach.missing_rows(_empty_gap(root)) == ""


def _empty_gap(root: Path) -> Path:
    """The same tree with the rows the failure named pasted into the table."""
    table = (
        READERS
        + '"tests/test_skills.py" = ["decisions/", "skills/"]\n"tests/test_pages.py" = ["docs/", "skills/"]\n'
    )
    (root / import_reach.READERS_TABLE).write_text(table, encoding="utf-8")
    return root


def test_the_table_covers_every_watched_path() -> None:
    declared = {path for _, read in import_reach.declared_readers(ROOT).items() for path in read}
    assert set(import_reach.WATCHED) <= declared


def test_a_docs_change_runs_the_layer_diagram_test_in_its_module_folder() -> None:
    """Issue #6375 moved the diagram test into the quality folder; the table must follow it."""
    readers = import_reach.path_readers(["docs/architecture/layers-and-imports.md"], ROOT)
    assert "src/dev_org/core/observe/quality/quality/tests/test_architecture_diagram.py" in readers


def test_the_decision_record_change_of_31_12_runs_the_decisions_guard() -> None:
    """PR #6331 added ADR-DEV-047 without its enforcement line; its checks missed the guard, and main went red."""
    changed = ["decisions/ADR-DEV-047-folder-path-shows-layer.md", "decisions/README.md"]
    outputs = module_tests.plan(changed, "pull_request", ROOT)
    assert outputs["code"] == "false"
    assert "tests/test_decisions_enforced.py" in outputs["tests"].split()
