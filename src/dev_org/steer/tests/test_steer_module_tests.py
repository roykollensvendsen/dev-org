"""A change to steering runs only the tests it can affect, and the list stays complete (issue #3054).

Steering means sending a message to a running engine session. Its folder names
its tests in ``module.toml``; the commands that use the folder are no declared
modules, so their tests stand in the same list.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_architecture import _dev_org_targets, _within

from dev_org.core.module_tests import classify, read_modules

ROOT = Path(__file__).resolve().parents[4]
STEER = "dev_org.steer"
STEER_FILE = "src/dev_org/steer/__init__.py"
OWN_TESTS = {"src/dev_org/steer/tests"}
#: The tests outside the folder that import ``steer``: the ``steer``, ``session``
#: and ``transcript`` commands' tests now lie in the folder itself (epic #5765).
COMMAND_TESTS = {
    "src/dev_org/agents/tests/test_session_history_wiring.py",
    "src/dev_org/commands/doctor/tests/test_doctor_installed_copy.py",
    "src/dev_org/commands/doctor/tests/test_isolation_note.py",
    "src/dev_org/core/delivery/tests/test_started_session_id.py",
    "src/dev_org/core/delivery_upkeep/tests/test_doctor_reads_no_machine_state.py",
    "src/dev_org/loop_control/tests/test_suggested_command_lines.py",
    "src/dev_org/settings/tests/test_one_project.py",
    "tests/test_issue_change_first_line.py",
}


def _named_tests() -> set[str]:
    (module,) = [module for module in read_modules(ROOT) if module.name == STEER]
    return set(module.tests)


def _unnamed(root: Path, named: set[str]) -> list[str]:
    """Each test file below ``root`` that imports the steering folder and is not in ``named``."""
    files = [*(root / "tests").rglob("test_*.py"), *(root / "src").rglob("test_*.py")]
    importing = {
        file.relative_to(root).as_posix()
        for file in files
        if any(_within(target, STEER) for target in _dev_org_targets(file))
    }
    # A named folder, such as the module's own tests folder, names each test inside it.
    return sorted(file for file in importing - named if not any(file.startswith(f"{n}/") for n in named))


def test_a_steer_change_runs_only_the_named_tests() -> None:
    result = classify([STEER_FILE], "pull_request", read_modules(ROOT))
    assert result["code"] == "false", "the whole suite would run"
    assert result["folders"] == "src/dev_org/steer"
    assert set(result["tests"].split()) == OWN_TESTS | COMMAND_TESTS


def test_a_change_to_the_guide_alone_runs_the_guide_test() -> None:
    result = classify(["src/dev_org/steer/AGENTS.md"], "pull_request", read_modules(ROOT))
    assert result["code"] == "false", "the whole suite would run"
    assert "src/dev_org/steer/tests" in result["tests"].split()


def test_every_test_that_imports_steer_is_named() -> None:
    named = _named_tests()
    missing = _unnamed(ROOT, named)
    assert missing == [], f"add to the tests in src/dev_org/steer/module.toml: {missing}"
    # Taken off the list, a test that imports the folder is reported by its name.
    assert _unnamed(ROOT, named - {"src/dev_org/loop_control/tests/test_suggested_command_lines.py"}) == [
        "src/dev_org/loop_control/tests/test_suggested_command_lines.py"
    ]


def test_each_way_to_import_steer_is_seen(tmp_path: Path) -> None:
    samples = {
        "tests/test_whole.py": "from dev_org import cli, steer\n",
        "tests/test_name.py": "from dev_org.steer import _can_steer\n",
        "tests/deep/test_inside.py": "def test_x():\n    import dev_org.steer\n",
        "src/dev_org/tui/tests/test_view.py": "from dev_org import steer as s\n",
        "tests/test_command.py": "from dev_org.commands import steer\n",
    }
    for name, text in samples.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert _unnamed(tmp_path, set()) == sorted(set(samples) - {"tests/test_command.py"})
