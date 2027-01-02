"""A clean room for running every dev-org command in this process (issue #5895, issue #5921).

The environment holds only what the room sets: every folder dev-org keeps
points into ``tmp_path``, the log store is a PostgreSQL address nobody listens
on, and ``PATH`` holds ``git`` and a ``gh`` that answers as an offline machine
does, so ``tmux``, ``ssh`` and every engine are missing tools rather than real
ones (GEN-R52). The working folder is an empty temporary one, and git may not
climb out of it, so no command finds a checkout.
"""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands.commands import describe
from dev_org.entries.commands.doctor import checks as doctor_checks
from dev_org.entries.commands.status import health_gather
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: An address on which nothing listens: the connection is refused at once.
UNREACHABLE_LOG = "postgresql://devorg@127.0.0.1:1/devorg?connect_timeout=2"

#: A ``gh`` that answers as it does on a machine with no network.
OFFLINE_GH = '#!/bin/sh\necho "error connecting to api.github.com" >&2\nexit 1\n'

#: What a command is given so it acts on temporary state.
#: Bare, ``upgrade`` would fetch and move the checkout the tests run from,
#: and ``keep`` would watch the loop until it is stopped.
AIMED_AT_THE_ROOM = {"upgrade": ["--checkout", "."], "keep": ["--once"]}

#: The suite's own guards, kept in the clean room so they still watch the run.
SUITE_GUARDS = ("DEVORG_CHILD_GUARD_", "PYTHONPATH", "PYTEST_", "TMPDIR")

#: Each environment variable the room points into ``tmp_path``, and its folder there.
FOLDERS = {
    "HOME": "home",
    "XDG_STATE_HOME": "state",
    "XDG_CONFIG_HOME": "config",
    "XDG_CACHE_HOME": "cache",
    "XDG_RUNTIME_DIR": "run",
    forms.STATE_DIR_ENV: "state/dev-org",
    forms.CONFIG_DIR_ENV: "config/dev-org",
    forms.LOG_DIR_ENV: "log",
    forms.WORKTREES_ROOT_ENV: "work",
    "TMUX_TMPDIR": "tmux",
}


def commands() -> list[str]:
    """Every command name in the table behind ``dev-org --help --json``."""
    return [entry["name"] for entry in describe(cli.build_parser())["commands"]]


def _tools(tmp_path: Path) -> Path:
    """A folder holding only ``git`` and the offline ``gh``."""
    tools = tmp_path / "bin"
    tools.mkdir()
    git = shutil.which("git")
    if git:
        (tools / "git").symlink_to(git)
    offline_gh = tools / "gh"
    offline_gh.write_text(OFFLINE_GH, encoding="utf-8")
    offline_gh.chmod(0o755)
    return tools


def enter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Set up the room and step into it; return the empty working folder."""
    tools = _tools(tmp_path)
    for key in list(os.environ):
        if not key.startswith(SUITE_GUARDS):
            monkeypatch.delenv(key)
    for key, name in FOLDERS.items():
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(key, str(tmp_path / name))
    # The temporary folder may lie inside a checkout; git must not climb into it.
    fixed = {"PATH": str(tools), "DEVORG_PG_DSN": UNREACHABLE_LOG, "GIT_CEILING_DIRECTORIES": str(tmp_path)}
    for key, value in {**fixed, "NO_COLOR": "1", "LC_ALL": "C.UTF-8", "TZ": "UTC", "COLUMNS": "80"}.items():
        monkeypatch.setenv(key, value)
    # These two paths are fixed at import, before the folders above are set.
    monkeypatch.setattr(health_gather, "MERGE_PASS_HEARTBEAT", tmp_path / "config" / "night-watch-heartbeat")
    monkeypatch.setattr(doctor_checks, "DEFAULT_WORKSPACE", forms.repos_dir() / "dev-org")
    room = tmp_path / "room"
    room.mkdir()
    # Commands that read dev-org's own code read the empty room instead: the scan
    # of every test file took a minute on a busy machine and proves nothing here.
    monkeypatch.setattr(maintainers, "default_root", lambda: room)
    monkeypatch.chdir(room)
    return room
