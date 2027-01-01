"""A delivery runs the git time-limit and folder-size guards and the module list checks locally (issues #5751 and #5841)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery import local_tests

if TYPE_CHECKING:
    import pathlib

TIME_LIMIT = "tests/test_every_git_call_has_a_time_limit.py"
STEER_LIST = "src/dev_org/service/delivery/steer/tests/test_steer_module_tests.py"
FOLDER_SIZE = "src/dev_org/core/observe/quality/quality/tests/test_folder_size.py"


def _project(root: pathlib.Path) -> pathlib.Path:
    """A checkout with two modules, of which only ``steer`` has a module-list test."""
    for module in ("steer", "clock"):
        (root / "src" / "dev_org" / "service" / "delivery" / module).mkdir(parents=True)
        (root / "src" / "dev_org" / "service" / "delivery" / module / "__init__.py").write_text("X = 1\n")
    (root / "tests").mkdir()
    (root / STEER_LIST).parent.mkdir(parents=True)
    (root / TIME_LIMIT).write_text("", encoding="utf-8")
    # The list test imports its module, so a change elsewhere does not reach it.
    (root / STEER_LIST).write_text("from dev_org.service.delivery import steer\n", encoding="utf-8")
    return root


def test_the_git_time_limit_guard_is_one_of_the_guards() -> None:
    assert TIME_LIMIT in local_tests.GUARDS


def test_a_steer_change_runs_its_module_list_test_and_the_time_limit_guard(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    chosen = local_tests.local_tests(["src/dev_org/service/delivery/steer/__init__.py"], root)
    # The module's own tests folder holds its list test since the move (epic #5765).
    assert chosen == ("src/dev_org/service/delivery/steer/tests", STEER_LIST, TIME_LIMIT)


def test_a_module_without_a_list_test_runs_only_the_guard(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    assert local_tests.local_tests(["src/dev_org/service/delivery/clock/__init__.py"], root) == (TIME_LIMIT,)


def test_a_file_outside_the_modules_names_no_module_list_test(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    assert local_tests.module_list_tests(["docs/steer.md", "src/dev_org/cli.py"], root) == ()


def test_a_new_test_runs_every_module_list_test_though_no_module_changed(tmp_path: pathlib.Path) -> None:
    """PR #5817 added a test that imports the voice module, and only CI saw its list lacked it."""
    root = _project(tmp_path)
    voice_list = "src/dev_org/entries/voice/tests/test_voice_module_tests.py"
    (root / voice_list).parent.mkdir(parents=True)
    (root / voice_list).write_text("", encoding="utf-8")
    added = "src/dev_org/entries/voice/tests/test_login_end_time.py"
    (root / added).write_text("from dev_org.entries.voice.look import LookService\n", encoding="utf-8")
    chosen = local_tests.local_tests([added, "docs/login.md"], root)
    assert {STEER_LIST, voice_list} <= set(chosen)
    # The new test runs, named alone or through its module's tests folder.
    assert {added, "src/dev_org/entries/voice/tests"} & set(chosen)


def test_the_folder_size_rule_is_one_of_the_guards() -> None:
    """PR #6444 added a file to a folder held at its count, and only CI saw the folder grow.

    The rule counts every source folder, so no choice by imports or names reaches it.
    """
    assert FOLDER_SIZE in local_tests.GUARDS
