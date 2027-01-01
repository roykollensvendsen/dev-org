"""A delivery's checks find every home folder inside the attempt (issue #4832, DEL-R38, DEL-R62).

The environment is built the way a real delivery builds it: the runner's
check environment, passed through the sealed box. The box's container
program is a stand-in that prints what it was asked, so the variables the
check would see are read from its ``--env`` arguments. The operator's own
folders are a temporary home with a settings file in it.
"""

from __future__ import annotations

import operator
import subprocess
import sys
from typing import TYPE_CHECKING

from dev_org.adapters.machines.runtime.check_box import CheckBox
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib

    import pytest

_FAKE_PODMAN = '#!/bin/sh\nfor a in "$@"; do echo "$a"; done\n'

#: Every variable a program reads to find a home folder.
_HOMES = ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")


def _operator_home(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """The operator's home, with its settings and every XDG folder named outright."""
    home = tmp_path / "operator"
    settings = home / ".config" / "dev-org" / "settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text("token = 'operator'\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    for name, folder in (
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_STATE_HOME", ".local/state"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_CACHE_HOME", ".cache"),
    ):
        monkeypatch.setenv(name, str(home / folder))
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    monkeypatch.delenv(forms.CONFIG_DIR_ENV, raising=False)
    return home


def _box_environment(tmp_path: pathlib.Path) -> tuple[dict[str, str], pathlib.Path]:
    """The variables a check sees in its box, and the working copy it runs in."""
    tree = tmp_path / "tree"
    tree.mkdir()
    workspace = tmp_path / "repo"
    workspace.mkdir()
    runner, _git = _make_runner(workspace)
    vars(runner).update(_active_worktree=tree)
    env = operator.methodcaller("_check_environment", "attempt-1", None)(runner)
    podman = tmp_path / "podman-bin" / "podman"
    podman.parent.mkdir()
    podman.write_text(_FAKE_PODMAN, encoding="utf-8")
    podman.chmod(0o755)
    box = CheckBox(git_dir=tmp_path / "no-git", forbidden=(), command=str(podman))
    printed = box("sh", cwd=tree, env=env, timeout=10).stdout.splitlines()
    pairs = [printed[i + 1] for i, word in enumerate(printed[:-1]) if word == "--env"]
    return dict(pair.split("=", 1) for pair in pairs), tree


def _run(code: str, env: dict[str, str], cwd: pathlib.Path) -> str:
    """What a Python check started with ``env`` prints."""
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def test_the_check_environment_points_every_home_into_the_sandbox(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HOME and all four XDG folders are set, and each lies in the working copy's sandbox."""
    owner = _operator_home(tmp_path, monkeypatch)
    env, tree = _box_environment(tmp_path)
    sandbox = tree / forms.SANDBOX_DIRNAME

    found = {name: env.get(name, "") for name in _HOMES}

    assert all(found.values()), found
    assert [name for name, folder in found.items() if not folder.startswith(f"{sandbox}/")] == []
    assert [name for name, folder in found.items() if folder.startswith(str(owner))] == []


def test_forms_folders_land_in_the_sandbox_under_checks(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dev-org's own two folders, asked for in a process the check starts, lie in the sandbox."""
    _operator_home(tmp_path, monkeypatch)
    env, tree = _box_environment(tmp_path)
    env["PYTHONPATH"] = ":".join(sys.path)
    code = "from dev_org.foundation.state import forms; print(forms.state_dir()); print(forms.config_dir())"

    state, config = _run(code, env, tree).splitlines()

    sandbox = tree / forms.SANDBOX_DIRNAME
    assert state.startswith(f"{sandbox}/")
    assert config.startswith(f"{sandbox}/")


def test_a_check_cannot_see_the_operators_config(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator's settings file exists, yet a check that opens it by ``~`` finds nothing there."""
    owner = _operator_home(tmp_path, monkeypatch)
    assert (owner / ".config" / "dev-org" / "settings.toml").is_file()
    env, tree = _box_environment(tmp_path)
    code = (
        "from pathlib import Path\n"
        "path = Path('~/.config/dev-org/settings.toml').expanduser()\n"
        "try:\n    path.open()\nexcept FileNotFoundError:\n    print('missing', path)\n"
    )

    said = _run(code, env, tree)

    assert said.startswith("missing ")
    assert said.removeprefix("missing ").startswith(f"{tree / forms.SANDBOX_DIRNAME}/")
