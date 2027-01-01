"""A delivery's local check installs what continuous integration installs (DEL-R62).

On the night of 13 to 14 December the local checks left out an optional part
of the project that GitHub's checks installed, so every delivery failed
locally while the same work passed on GitHub. These tests compare how the two
install the project and fail when they differ.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from dev_org.service.delivery.delivery_wiring import DELIVERY_VERIFY_COMMAND

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"

#: The flags that decide which optional parts of the project get installed.
_EXTRA_FLAGS = ("--all-extras", "--extra", "--no-extra", "--only-group", "--group", "--no-dev")


def _extras(words: list[str]) -> list[str]:
    """The flags (with their values) that choose optional parts, in order."""
    chosen: list[str] = []
    for index, word in enumerate(words):
        name = word.split("=", 1)[0]
        if name not in _EXTRA_FLAGS:
            continue
        if "=" in word or name in ("--all-extras", "--no-dev"):
            chosen.append(word)
        elif index + 1 < len(words):
            chosen.append(f"{name}={words[index + 1]}")
    return chosen


def _workflow_installs() -> list[list[str]]:
    """Every ``uv sync`` the checks workflow runs, as its words."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    return [
        shlex.split(match.group(1))
        for line in lines
        if (match := re.search(r"^\s*-?\s*run:\s*(uv sync\b.*)$", line))
    ]


def test_github_and_the_local_check_install_the_same_optional_parts() -> None:
    installs = _workflow_installs()
    assert installs, "the checks workflow installs the project with uv sync"
    local = _extras(shlex.split(DELIVERY_VERIFY_COMMAND))
    for words in installs:
        assert _extras(words) == local, (
            f"GitHub installs with {' '.join(words)!r} but the local check runs "
            f"{DELIVERY_VERIFY_COMMAND!r}; the optional parts they install differ"
        )


def test_the_comparison_catches_a_local_check_that_leaves_an_extra_out() -> None:
    assert _extras(shlex.split("uv run dev-org check")) != _extras(
        shlex.split("uv sync --locked --all-extras")
    )
    assert _extras(shlex.split("uv run --extra dev dev-org check")) == ["--extra=dev"]


def test_the_delivery_check_installs_every_extra_as_ci_does() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"uv sync .*--all-extras", workflow)
    assert "--all-extras" in DELIVERY_VERIFY_COMMAND.split()
    assert DELIVERY_VERIFY_COMMAND.endswith("dev-org check")
