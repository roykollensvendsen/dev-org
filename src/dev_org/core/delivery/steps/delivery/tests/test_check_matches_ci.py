"""The local checks install the same optional dependency groups as CI (DEL-R62, issue #5846).

When the local checks installed fewer groups than CI, a test needing a missing
group was skipped on the hub and failed in CI (cause A1 of epic #1277). These
tests read the groups CI's checks workflow installs and the groups the local
checks' ``uv`` flag installs, and fail naming each group one side lacks.
"""

from __future__ import annotations

import re
import shlex
import tomllib
from pathlib import Path

from dev_org.core.delivery.steps.delivery.collect_first import COLLECT_COMMAND
from dev_org.model.results.check_extras import EXTRAS_FLAG
from dev_org.service.delivery.delivery_wiring import DELIVERY_VERIFY_COMMAND

ROOT = Path(__file__).resolve().parents[7]
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"

_SYNC_LINE = re.compile(r"^\s*-?\s*run:\s*(uv sync\b.*)$", re.MULTILINE)


def _project_groups() -> set[str]:
    """Every optional dependency group the project declares."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    return set(project.get("optional-dependencies", {}))


def _groups_of(words: list[str], every: set[str]) -> set[str]:
    """The groups a ``uv`` command line's flags install: all of them, or each ``--extra`` named."""
    if "--all-extras" in words:
        return set(every)
    named = {words[i + 1] for i, word in enumerate(words[:-1]) if word == "--extra"}
    return named | {word.split("=", 1)[1] for word in words if word.startswith("--extra=")}


def ci_groups(workflow: str, every: set[str]) -> set[str]:
    """The groups any ``uv sync`` step of the workflow installs."""
    found: set[str] = set()
    for line in _SYNC_LINE.findall(workflow):
        found |= _groups_of(shlex.split(line), every)
    return found


def local_groups(every: set[str]) -> set[str]:
    """The groups the local checks' ``uv`` flag installs."""
    return _groups_of(shlex.split(EXTRAS_FLAG), every)


def differences(ci: set[str], local: set[str]) -> list[str]:
    """One line for each group that one side installs and the other does not."""
    lines = [f"{group}: installed by CI, not by the local checks" for group in sorted(ci - local)]
    return lines + [f"{group}: installed by the local checks, not by CI" for group in sorted(local - ci)]


def test_the_local_checks_install_the_groups_ci_installs() -> None:
    every = _project_groups()
    ci = ci_groups(WORKFLOW.read_text(), every)
    assert ci, "found no uv sync step in the checks workflow"
    assert differences(ci, local_groups(every)) == []


def test_a_difference_names_each_group_missing_from_either_side() -> None:
    every = {"dev", "store-pg", "move"}
    workflow = "jobs:\n  a:\n    steps:\n      - run: uv sync --locked --extra dev --extra=store-pg\n"
    assert ci_groups(workflow, every) == {"dev", "store-pg"}
    assert differences({"dev", "store-pg"}, {"dev", "move"}) == [
        "store-pg: installed by CI, not by the local checks",
        "move: installed by the local checks, not by CI",
    ]


def test_every_local_command_that_runs_the_checks_takes_the_one_flag() -> None:
    for command in (DELIVERY_VERIFY_COMMAND, COLLECT_COMMAND):
        assert shlex.split(command)[:3] == ["uv", "run", EXTRAS_FLAG]
