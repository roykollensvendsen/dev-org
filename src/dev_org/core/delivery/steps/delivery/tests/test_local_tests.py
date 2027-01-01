"""A delivery runs locally only the tests touching its change, with CI's guards (issue #3211)."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from dev_org.core.delivery.checks.module_tests import CHOSEN_TESTS_ENV
from dev_org.core.delivery.steps.delivery import local_tests
from dev_org.core.delivery.steps.delivery.checks import ChecksMixin

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping


def _project(root: pathlib.Path) -> pathlib.Path:
    """A checkout with no declared modules, so CI's rule asks for the whole suite."""
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "clock.py").write_text("X = 1\n", encoding="utf-8")
    (root / "tests").mkdir()
    files = {
        "test_architecture.py": "",
        "test_manifest.py": "",
        "test_clock.py": "from pkg import clock\n",
        "test_dotted.py": "import pkg.clock\n",
        "test_other.py": "from pkg import other\n",
    }
    for name, text in files.items():
        (root / "tests" / name).write_text(text, encoding="utf-8")
    return root


def test_a_change_runs_its_own_tests_and_the_guards_not_the_suite(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    assert local_tests.local_tests(["src/pkg/clock.py"], root) == (
        "tests/test_architecture.py",
        "tests/test_clock.py",
        "tests/test_dotted.py",
        "tests/test_manifest.py",
        "tests/test_other.py",  # it reaches no source file, so the imports cannot rule it out
    )


def test_a_wide_choice_runs_only_the_tests_that_name_the_change(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    (root / "src" / "pkg" / "hub.py").write_text("from pkg import clock\n", encoding="utf-8")
    for number in range(local_tests.WIDE_FLOOR):
        (root / "tests" / f"test_far_{number}.py").write_text("from pkg import hub\n", encoding="utf-8")
    chosen = local_tests.local_tests(["src/pkg/clock.py"], root)
    assert [test for test in chosen if "test_far_" in test] == []
    assert {"tests/test_clock.py", "tests/test_dotted.py"} <= set(chosen)


def test_a_changed_test_runs_itself_with_the_guards(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    chosen = local_tests.local_tests(["tests/test_other.py", "docs/note.md"], root)
    assert chosen == ("tests/test_architecture.py", "tests/test_manifest.py", "tests/test_other.py")


def test_a_doubt_still_runs_the_whole_suite(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    assert local_tests.local_tests([], root) == ()


def test_a_broad_change_runs_the_tests_that_name_it_not_the_whole_suite(tmp_path: pathlib.Path) -> None:
    """The whole suite outlasts a delivery's 30 minutes; CI runs it (issue #5764)."""
    root = _project(tmp_path)
    chosen = local_tests.local_tests(["conftest.py", "tests/test_other.py"], root)
    assert chosen
    assert "tests/test_other.py" in chosen
    assert "tests/test_architecture.py" in chosen


class _Runner(ChecksMixin):
    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        self.seen: list[str] = []
        self.emitted = []
        self.verify_commands = ("tests",)
        self.verify_budget_s = 60
        self.scratch_root = None

    def check_runner(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, timeout
        self.seen.append(env[CHOSEN_TESTS_ENV])
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    def _git(self, *args: str) -> str:
        return "" if args == ("remote",) else "src/pkg/clock.py\n"

    def _emit(self, record: dict[str, object]) -> None:
        self.emitted.append(record)

    emitted: list[dict[str, object]]

    def _active_dir(self) -> pathlib.Path:
        return self.root

    def _end_leftover_processes_in_folder(self, external_id: str) -> None:
        del external_id

    def verify(self) -> dict[str, object]:
        return self._verify(branch="b")

    def measure(self) -> None:
        ids = cast("Any", SimpleNamespace(id="x"))
        self._record_checks_measured(task=ids, attempt=ids, external_id="GH-1", verification=self.verify())


def test_the_delivery_check_names_only_the_touching_tests(tmp_path: pathlib.Path) -> None:
    runner = _Runner(_project(tmp_path))
    verification = runner.verify()
    chosen = ("test_architecture", "test_clock", "test_dotted", "test_manifest", "test_other")
    assert runner.seen == [" ".join(f"tests/{name}.py" for name in chosen)]
    assert verification["tests"] == runner.seen[0].split()


def test_each_delivery_check_step_keeps_its_time_and_the_machine_load(tmp_path: pathlib.Path) -> None:
    results = _Runner(_project(tmp_path)).verify()["results"]
    assert isinstance(results, list)
    (step,) = results
    assert {"elapsed_s", "load_1m", "load_5m", "load_15m"} <= set(step)


def test_the_trace_keeps_each_check_steps_time_and_the_machine_load(tmp_path: pathlib.Path) -> None:
    runner = _Runner(_project(tmp_path))
    runner.measure()
    (record,) = runner.emitted
    payload = cast("dict[str, Any]", record["payload"])
    (step,) = payload["steps"]
    assert set(step) == {"command", "elapsed_s", "load_1m", "load_5m", "load_15m"}


def test_a_new_view_test_runs_the_guard_on_its_recorded_time() -> None:
    """PR #3747 went red in CI only: the delivery never ran the guard on view test times."""
    root = Path(__file__).resolve().parents[7]
    changed = [
        "src/dev_org/service/journal/quality_reading.py",
        "src/dev_org/entries/tui/tests/test_complexity_door.py",
    ]
    assert (
        "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py"
        in local_tests.local_tests(changed, root)
    )


def test_a_new_import_runs_the_quality_ratchet_before_ci_does() -> None:
    """PR #5038 went red in CI only: its new import broke four stable modules' dependencies.

    The import made ``attempts`` less stable than four modules that import it,
    and the whole-system ratchet that refuses such breaks was never chosen locally.
    """
    root = Path(__file__).resolve().parents[7]
    changed = [
        "src/dev_org/service/delivery/attempts/finish.py",
        "src/dev_org/service/delivery/attempts/module.toml",
        "src/dev_org/adapters/gateway/tests/test_seams.py",
    ]
    assert (
        "src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet.py"
        in local_tests.local_tests(changed, root)
    )


def test_a_test_that_names_a_changed_file_by_its_path_is_picked(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    (root / "tests" / "test_reads_clock.py").write_text('RULE = "src/pkg/clock.py"\n', encoding="utf-8")
    assert "tests/test_reads_clock.py" in local_tests.touching_tests(["src/pkg/clock.py"], root)


def test_a_change_to_the_module_rule_picks_the_test_that_loads_it_by_path() -> None:
    root = Path(__file__).resolve().parents[7]
    chosen = local_tests.touching_tests(["src/dev_org/core/delivery/checks/module_tests.py"], root)
    assert "tests/test_ci_module_tests.py" in chosen


def test_a_test_reaching_a_changed_module_through_two_others_is_picked(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    for name, text in {
        "a.py": "from pkg import b\n",
        "b.py": "from pkg import c\n",
        "c.py": "X = 1\n",
    }.items():
        (root / "src" / "pkg" / name).write_text(text, encoding="utf-8")
    (root / "tests" / "test_chain.py").write_text("from pkg import a\n", encoding="utf-8")
    chosen = local_tests.touching_tests(["src/pkg/c.py"], root)
    assert "tests/test_chain.py" in chosen
    assert "tests/test_clock.py" not in chosen


def test_pr_5769s_change_picks_both_tests_ci_was_red_on() -> None:
    """PR #5769 passed its local check and went red in CI on two tests it never picked (issue #5781)."""
    root = Path(__file__).resolve().parents[7]
    changed = [
        "scripts/ci_changes.py",
        "src/dev_org/core/delivery/checks/import_reach.py",
        "src/dev_org/core/delivery/checks/module_tests.py",
        "tests/test_import_reach.py",
        "src/dev_org/core/delivery/steps/delivery/tests/test_local_tests.py",
        "src/dev_org/core/delivery/steps/delivery/tests/test_redelivery_runs_red_tests.py",
    ]
    # The full reach finds both; the local check itself may run fewer where the
    # reach is most of the suite, and a redelivery adds CI's red tests (#5501, #5851).
    chosen = local_tests.touching_tests(changed, root)
    assert {
        "tests/test_ci_module_tests.py",
        "src/dev_org/core/delivery/steps/delivery/tests/test_local_tests_guards.py",
    } <= set(chosen)


def test_choosing_the_tests_of_a_one_file_change_stays_quick() -> None:
    """Choosing must stay a small part of the minutes the local check saves (issue #3211)."""
    root = Path(__file__).resolve().parents[7]
    started = time.perf_counter()
    chosen = local_tests.local_tests(["src/dev_org/core/delivery/steps/delivery/local_tests.py"], root)
    assert chosen
    assert time.perf_counter() - started < 15
