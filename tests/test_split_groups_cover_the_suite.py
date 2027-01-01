"""The CI groups together run every test exactly once (issue #1373).

PR #1369 passed its own run while main failed the declared-imports rule. The
cause was the group selection: pytest-randomly shuffled the tests before
pytest-split cut them into groups, and each group job shuffled with a seed of
its own, so the groups cut different lists. In that run 769 of 3628 tests ran
in no group, every architecture test among them. These tests collect a small
suite the way each CI group does and check the groups add up to the whole.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

import pytest
from _nested_run import plain_env

from dev_org.entries.commands import check

ROOT = pathlib.Path(__file__).parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"
SPLITS = 4


def _suite(folder: pathlib.Path) -> list[str]:
    """A small suite with recorded durations, like the repository's own."""
    names: list[str] = []
    durations: dict[str, float] = {}
    for module in range(6):
        lines = []
        for case in range(8):
            name = f"test_m{module}.py::test_c{case}"
            names.append(name)
            durations[name] = 0.1 * ((module * 8 + case) % 5 + 1)
            lines.append(f"def test_c{case}():\n    pass\n")
        (folder / f"test_m{module}.py").write_text("\n".join(lines))
    # Two tests new to the durations file, as a fresh PR's tests are.
    (folder / "test_new.py").write_text("def test_a():\n    pass\n\ndef test_b():\n    pass\n")
    names += ["test_new.py::test_a", "test_new.py::test_b"]
    (folder / ".test_durations").write_text(json.dumps(durations))
    (folder / "pytest.ini").write_text("[pytest]\n")
    return sorted(names)


def _collect(folder: pathlib.Path, args: str) -> list[str]:
    env = {k: v for k, v in plain_env().items() if k != "PYTEST_CURRENT_TEST"}
    command = [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-q",
        "-p",
        "no:cacheprovider",
        *args.split(),
    ]
    done = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    return [line for line in done.stdout.splitlines() if "::" in line]


def _groups(folder: pathlib.Path, monkeypatch: pytest.MonkeyPatch, seed_of: list[str | None]) -> list[str]:
    """Every group's tests, each group's job given the seed it would see."""
    picked: list[str] = []
    for group, seed in enumerate(seed_of, start=1):
        monkeypatch.setenv("DEVORG_TEST_SPLITS", str(SPLITS))
        monkeypatch.setenv("DEVORG_TEST_GROUP", str(group))
        if seed is None:
            monkeypatch.delenv("DEVORG_TEST_SEED", raising=False)
        else:
            monkeypatch.setenv("DEVORG_TEST_SEED", seed)
        picked += _collect(folder, check.split_args())
    return picked


@pytest.mark.parametrize("seed", [None, "50044815649"])
def test_the_groups_of_one_run_run_every_test_exactly_once(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, seed: str | None
) -> None:
    every = _suite(tmp_path)
    picked = _groups(tmp_path, monkeypatch, [seed] * SPLITS)
    assert sorted(picked) == every


def test_groups_shuffled_with_seeds_of_their_own_lose_tests(tmp_path: pathlib.Path) -> None:
    """The failure this issue fixes, kept as proof the suite above can see it."""
    every = _suite(tmp_path)
    picked: list[str] = []
    for group, seed in enumerate(("1279737614", "998502925", "545966840", "1300188485"), start=1):
        picked += _collect(tmp_path, f"--splits {SPLITS} --group {group} -p randomly --randomly-seed={seed}")
    assert sorted(picked) != every


def test_every_group_job_of_a_run_gets_the_same_seed() -> None:
    text = WORKFLOW.read_text()
    assert re.search(r"^\s+DEVORG_TEST_SEED: \$\{\{ github\.run_id \}\}$", text, re.MULTILINE)
