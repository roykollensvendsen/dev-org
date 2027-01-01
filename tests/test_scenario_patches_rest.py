"""The later prepared changes apply and pass their own tests, and none is missing (issue #2820)."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest
from _nested_run import plain_env

from dev_org.core.generation.scenarios.scenario import load_scenario
from dev_org.model.board.board_files import expected_files

ROOT = pathlib.Path(__file__).parent.parent
SCENARIO = ROOT / "example" / "scenario"
SOLUTIONS = SCENARIO / "solutions"

CI_ONLY = "ci-only-test"
RED_FIRST = "red-first"
UNCOMMITTED = "uncommitted"
KEYS = ("long-title", CI_ONLY, "first-attempt-fails", "first-call-errors", UNCOMMITTED)

#: The outcomes that need a finished change to apply.
MERGING = ("merged", "merged-after-retry")

#: The cases whose patches issue #2806 writes and tests.
WRITTEN_ELSEWHERE = frozenset({"plain", "same-file-a", "same-file-b", "chain-first", "chain-second"})

#: A package that builds without the network: its build backend lies in the project itself.
PACKAGE = {
    "pyproject.toml": """\
[project]
name = "sample"
version = "1"

[build-system]
requires = []
build-backend = "backend"
backend-path = ["."]
""",
    "backend.py": """\
import pathlib
import zipfile


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    name = "sample-1-py3-none-any.whl"
    with zipfile.ZipFile(pathlib.Path(wheel_directory) / name, "w") as wheel:
        wheel.writestr("sample-1.dist-info/METADATA", "Metadata-Version: 2.1\\nName: sample\\nVersion: 1\\n")
    return name
""",
}


def _run(folder: pathlib.Path, *command: str, ci: bool = False) -> subprocess.CompletedProcess[str]:
    """Run a command with ``CI`` set only when asked, and no Git folder from a hook."""
    env = {name: value for name, value in plain_env().items() if not name.startswith("GIT_")}
    env.pop("CI", None)
    if ci:
        env["CI"] = "true"
    return subprocess.run(
        command, cwd=folder, env=env, capture_output=True, text=True, check=False, timeout=60
    )


def _touched(key: str) -> set[str]:
    """The files a patch changes; Git leaves out paths outside the folder it runs in, so the root."""
    listed = _run(ROOT, "git", "apply", "--numstat", str(SOLUTIONS / f"{key}.patch"))
    assert listed.returncode == 0, listed.stderr
    return {line.split("\t")[2] for line in listed.stdout.splitlines()}


def _patched_project(folder: pathlib.Path, key: str) -> pathlib.Path:
    """A throwaway repository holding a small package and one applied patch."""
    folder.mkdir()
    for name, text in PACKAGE.items():
        (folder / name).write_text(text, encoding="utf-8")
    made = _run(folder, "git", "init", "--quiet")
    assert made.returncode == 0, made.stderr
    applied = _run(folder, "git", "apply", "--index", str(SOLUTIONS / f"{key}.patch"))
    assert applied.returncode == 0, applied.stderr
    return folder


def _own_tests(project: pathlib.Path, key: str, *, ci: bool) -> subprocess.CompletedProcess[str]:
    """Run the tests the patch brought, with the reason of every skip in the output."""
    names = sorted(name for name in _touched(key) if name.startswith("tests/"))
    assert names
    options = ("-q", "-rs", "-p", "no:cacheprovider", "--rootdir=.")
    return _run(project, sys.executable, "-m", "pytest", *options, *names, ci=ci)


def _missing(solutions: pathlib.Path) -> list[str]:
    """The cases that should merge but have no patch, leaving out those written elsewhere."""
    cases = load_scenario(SCENARIO / "scenario.toml").cases
    needed = {case.key for case in cases if case.outcome in MERGING} - WRITTEN_ELSEWHERE
    return sorted(key for key in needed if not (solutions / f"{key}.patch").is_file())


@pytest.mark.parametrize("key", KEYS)
def test_a_patch_touches_only_the_files_its_case_lists(key: str) -> None:
    bodies = {case.key: case.body for case in load_scenario(SCENARIO / "scenario.toml").cases}

    assert _touched(key) == expected_files(bodies[key])


@pytest.mark.parametrize("key", KEYS)
def test_a_patch_applies_and_its_own_tests_pass(key: str, tmp_path: pathlib.Path) -> None:
    project = _patched_project(tmp_path / "project", key)

    in_ci = _own_tests(project, key, ci=True)
    assert in_ci.returncode == os.EX_OK, in_ci.stdout + in_ci.stderr
    assert "passed" in in_ci.stdout
    assert "skipped" not in in_ci.stdout

    # Only the build test waits for CI; the others run on any machine.
    local = _own_tests(project, key, ci=False)
    assert local.returncode == os.EX_OK, local.stdout + local.stderr
    assert ("skipped" in local.stdout) == (key == CI_ONLY)
    assert ("passed" in local.stdout) == (key != CI_ONLY)


def test_every_case_that_should_merge_has_a_patch() -> None:
    missing = _missing(SOLUTIONS)

    assert not missing, f"cases without a prepared change: {', '.join(missing)}"


def test_a_missing_patch_is_named(tmp_path: pathlib.Path) -> None:
    (tmp_path / "long-title.patch").touch()

    assert _missing(tmp_path) == [CI_ONLY, "first-attempt-fails", "first-call-errors", RED_FIRST, UNCOMMITTED]


@pytest.mark.parametrize("key", [RED_FIRST, f"{RED_FIRST}-broken"])
def test_both_red_first_patches_touch_only_the_files_its_case_lists(key: str) -> None:
    bodies = {case.key: case.body for case in load_scenario(SCENARIO / "scenario.toml").cases}

    assert _touched(key) == expected_files(bodies[RED_FIRST])


def test_the_broken_red_first_change_fails_only_in_ci_and_the_finished_one_passes(
    tmp_path: pathlib.Path,
) -> None:
    broken = _patched_project(tmp_path / "broken", f"{RED_FIRST}-broken")
    finished = _patched_project(tmp_path / "finished", RED_FIRST)

    on_machine = _own_tests(broken, f"{RED_FIRST}-broken", ci=False)
    assert on_machine.returncode == os.EX_OK, on_machine.stdout + on_machine.stderr
    assert "1 passed" in on_machine.stdout
    in_ci = _own_tests(broken, f"{RED_FIRST}-broken", ci=True)
    assert in_ci.returncode != os.EX_OK, in_ci.stdout
    assert "1 failed" in in_ci.stdout

    for ci in (False, True):
        mended = _own_tests(finished, RED_FIRST, ci=ci)
        assert mended.returncode == os.EX_OK, mended.stdout + mended.stderr
        assert "failed" not in mended.stdout
