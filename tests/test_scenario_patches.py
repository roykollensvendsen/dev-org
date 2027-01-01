"""The prepared changes of the five plain test issues apply and pass their own tests (issue #2806)."""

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

#: Each case with the patches its project already holds when it starts.
EARLIER: dict[str, tuple[str, ...]] = {
    "plain": (),
    "same-file-a": (),
    "same-file-b": (),
    "chain-first": (),
    "chain-second": ("chain-first",),
}


def _clean_env() -> dict[str, str]:
    """No worker options from the parent run, and no Git folder from a hook."""
    return {name: value for name, value in plain_env().items() if not name.startswith("GIT_")}


def _run(project: pathlib.Path, *command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=project, env=_clean_env(), capture_output=True, text=True, check=False, timeout=60
    )


def _apply(project: pathlib.Path, key: str) -> subprocess.CompletedProcess[str]:
    """Apply one patch the way the scripted engine applies a prepared change."""
    return _run(project, "git", "apply", "--index", str(SCENARIO / "solutions" / f"{key}.patch"))


def _touched(key: str) -> set[str]:
    """The files a patch changes; Git leaves out paths outside the folder it runs in, so the root."""
    listed = _run(ROOT, "git", "apply", "--numstat", str(SCENARIO / "solutions" / f"{key}.patch"))
    assert listed.returncode == 0, listed.stderr
    return {line.split("\t")[2] for line in listed.stdout.splitlines()}


def _project(folder: pathlib.Path) -> pathlib.Path:
    """A throwaway repository without any of the files the patches bring."""
    folder.mkdir()
    made = _run(folder, "git", "init", "--quiet")
    assert made.returncode == 0, made.stderr
    return folder


@pytest.mark.parametrize("key", EARLIER)
def test_a_patch_touches_only_the_files_its_case_lists(key: str) -> None:
    bodies = {case.key: case.body for case in load_scenario(SCENARIO / "scenario.toml").cases}

    assert _touched(key) == expected_files(bodies[key])


@pytest.mark.parametrize("key", EARLIER)
def test_a_patch_applies_and_its_own_tests_pass(key: str, tmp_path: pathlib.Path) -> None:
    project = _project(tmp_path / "project")
    for name in (*EARLIER[key], key):
        applied = _apply(project, name)
        assert applied.returncode == 0, applied.stderr

    own_tests = sorted(name for name in _touched(key) if name.startswith("tests/"))
    assert own_tests
    ran = _run(
        project, sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir=.", *own_tests
    )

    assert ran.returncode == os.EX_OK, ran.stdout + ran.stderr


def test_the_same_file_pair_apply_alone_and_meet_in_one_file(tmp_path: pathlib.Path) -> None:
    for key in ("same-file-a", "same-file-b"):
        applied = _apply(_project(tmp_path / key), key)
        assert applied.returncode == 0, applied.stderr

    assert "ops.py" in _touched("same-file-a") & _touched("same-file-b")

    # Whichever lands second cannot simply be applied: it has to be rebased.
    second = _apply(tmp_path / "same-file-a", "same-file-b")
    assert second.returncode != 0
    assert "ops.py" in second.stderr
