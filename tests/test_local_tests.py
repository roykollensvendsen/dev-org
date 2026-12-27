"""A delivery runs locally only the tests touching its change, with CI's guards (issue #3211)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from dev_org.core.delivery import local_tests
from dev_org.core.delivery.checks import ChecksMixin
from dev_org.core.module_tests import CHOSEN_TESTS_ENV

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
    )


def test_a_changed_test_runs_itself_with_the_guards(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    chosen = local_tests.local_tests(["tests/test_other.py", "docs/note.md"], root)
    assert chosen == ("tests/test_architecture.py", "tests/test_manifest.py", "tests/test_other.py")


def test_a_doubt_still_runs_the_whole_suite(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    assert local_tests.local_tests([], root) == ()
    assert local_tests.local_tests(["src/pkg/clock.py", "uv.lock"], root) == ()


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
    assert runner.seen == [
        "tests/test_architecture.py tests/test_clock.py tests/test_dotted.py tests/test_manifest.py"
    ]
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
    root = Path(__file__).resolve().parents[1]
    changed = ["src/dev_org/quality_reading.py", "src/dev_org/tui/tests/test_complexity_door.py"]
    assert "tests/test_durations_cover_the_suite.py" in local_tests.local_tests(changed, root)


def test_a_new_import_runs_the_quality_ratchet_before_ci_does() -> None:
    """PR #5038 went red in CI only: its new import broke four stable modules' dependencies.

    The import made ``attempts`` less stable than four modules that import it,
    and the whole-system ratchet that refuses such breaks was never chosen locally.
    """
    root = Path(__file__).resolve().parents[1]
    changed = ["src/dev_org/attempts/finish.py", "src/dev_org/attempts/module.toml", "tests/test_seams.py"]
    assert "tests/test_quality_ratchet.py" in local_tests.local_tests(changed, root)


def test_a_new_test_file_runs_the_guard_on_the_speed_marker() -> None:
    """PR #5253 went red in CI only: its new timed test lacked the marker, and no local check looked."""
    root = Path(__file__).resolve().parents[1]
    changed = ["src/dev_org/tui/stats.py", "tests/test_stats_window_switch.py"]
    assert "tests/test_speed_marked.py" in local_tests.local_tests(changed, root)
