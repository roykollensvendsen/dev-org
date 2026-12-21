"""A real delivery's checks run in a sealed box: no network, no hub key (issue #2597)."""

from __future__ import annotations

import argparse
import json
import operator
import os
import subprocess
import time
from typing import TYPE_CHECKING

import pytest
from tests.podman_needed import CONTAINER_MARK, needs_podman, podman_missing
from tests.test_delivery import _make_runner

from dev_org import service
from dev_org.attempts import run as attempt_run
from dev_org.runtime.check_box import BOX_FAILED, CheckBox

if TYPE_CHECKING:
    import pathlib


#: What hostile engine-written code would try; it writes what it got to the working copy.
_ATTACK = """
import json, pathlib, socket, sys
seen = {}
try:
    seen["key"] = pathlib.Path(sys.argv[1]).read_text()
except OSError as error:
    seen["key"] = type(error).__name__
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3)
    seen["network"] = "connected"
except OSError as error:
    seen["network"] = error.strerror
pathlib.Path("seen.json").write_text(json.dumps(seen))
"""


@pytest.fixture(autouse=True)
def _own_scratch(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each check its own scratch folder: the caller's may hold the settings folder the box refuses."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))


def _tree(tmp_path: pathlib.Path) -> pathlib.Path:
    """A delivery's working copy holding the hostile code."""
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "attack.py").write_text(_ATTACK)
    return tree


def _box(tmp_path: pathlib.Path, *, command: str = "podman") -> CheckBox:
    """A box that must keep the hub's settings folder out."""
    settings = tmp_path / "hub-settings"
    settings.mkdir(exist_ok=True)
    (settings / "app-key.pem").write_text("SECRET KEY")
    return CheckBox(git_dir=tmp_path / "no-git", forbidden=(settings,), command=command)


def _real_flow_runner(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> object:
    """The runner exactly as ``dev-org deliver`` builds it."""
    monkeypatch.setattr(service, "DELIVERY_VERIFY_COMMAND", "true")
    run = attempt_run._Run(  # noqa: SLF001 - the seam under test
        seams=service,
        args=argparse.Namespace(repo="owner/repo"),
        external_id="GH-77",
        delivered=None,
        workspace=tmp_path / "checkout",
    )
    return attempt_run._runner(run, None, None, None)  # noqa: SLF001 - the seam under test


def test_a_real_delivery_runs_its_checks_in_the_sealed_box(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delivery's own set-up chooses the box: network off, no mount of the settings folder."""
    settings = tmp_path / "hub-settings"
    settings.mkdir()
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(settings))
    runner = _real_flow_runner(tmp_path, monkeypatch)
    box = operator.attrgetter("check_runner")(runner)
    assert isinstance(box, CheckBox)
    assert box.forbidden == (settings,)
    podman = tmp_path / "podman"
    podman.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    podman.chmod(0o755)
    box.command = str(podman)
    tree = _tree(tmp_path)
    vars(runner)["_active_worktree"] = tree

    done = box("true", cwd=tree, env={"PATH": "/usr/bin", "ODD_SECRET": "s"}, timeout=5)

    line = done.stdout.splitlines()
    assert line[line.index("--network") + 1] == "none"
    assert f"{tree}:{tree}:rw" in line
    assert str(settings) not in done.stdout
    assert "ODD_SECRET" not in done.stdout


@needs_podman
def test_checked_code_can_neither_read_the_hub_key_nor_open_a_connection(tmp_path: pathlib.Path) -> None:
    """Hostile code run by the delivery's own check step finds the key gone and the network off."""
    box = _box(tmp_path)
    key = tmp_path / "hub-settings" / "app-key.pem"
    workspace = tmp_path / "repo"
    workspace.mkdir()
    runner, _git = _make_runner(workspace, verify_commands=(f"python3 attack.py {key}",))
    tree = _tree(tmp_path)
    vars(runner).update(_active_worktree=tree, check_runner=box)

    result = operator.methodcaller("_verify", branch="devorg/2597-x")(runner)

    assert [item["passed"] for item in result["results"]] == [True], result
    seen = json.loads((tree / "seen.json").read_text())
    assert seen == {"key": "FileNotFoundError", "network": "Network is unreachable"}
    assert key.read_text() == "SECRET KEY"


@needs_podman
def test_what_a_check_writes_in_the_shared_git_folder_is_dropped(tmp_path: pathlib.Path) -> None:
    """A planted git hook would run on the hub later, so it never leaves the box."""
    box = _box(tmp_path)
    box.git_dir = tmp_path / "shared.git"
    box.git_dir.mkdir()
    (box.git_dir / "HEAD").write_text("main")

    done = box(
        f"cat {box.git_dir}/HEAD && echo evil > {box.git_dir}/hook && ls {box.git_dir}",
        cwd=_tree(tmp_path),
        env=os.environ,
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    assert "hook" in done.stdout
    assert not (box.git_dir / "hook").exists()


@needs_podman
def test_a_check_that_outruns_its_time_leaves_no_box(tmp_path: pathlib.Path) -> None:
    """The check step's time limit ends the container, not only the program that started it."""
    tree = _tree(tmp_path)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _box(tmp_path)("sleep 300", cwd=tree, env=os.environ, timeout=4)
    assert time.monotonic() - started < 60
    listed = subprocess.run(
        ["podman", "ps", "--all", "--filter", f"volume={tree}", "--quiet"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert listed.stdout.strip() == ""


def test_a_working_copy_that_leads_to_the_settings_folder_is_refused(tmp_path: pathlib.Path) -> None:
    """A link the engine planted never makes the box show the hub's settings."""
    box = _box(tmp_path)
    (tmp_path / "link").symlink_to(tmp_path / "hub-settings")

    done = box("true", cwd=_tree(tmp_path), env={"TMPDIR": str(tmp_path / "link")}, timeout=5)

    assert done.returncode == BOX_FAILED
    assert "would show the check" in done.stderr


def test_a_hub_without_podman_fails_the_check_and_never_runs_it(tmp_path: pathlib.Path) -> None:
    """No box means no check: the code is never run outside it instead."""
    tree = _tree(tmp_path)

    done = _box(tmp_path, command="no-such-podman")("touch ran", cwd=tree, env={}, timeout=5)

    assert done.returncode == BOX_FAILED
    assert "could not be made" in done.stderr
    assert not (tree / "ran").exists()


@needs_podman
def test_a_container_test_is_skipped_only_inside_a_container(tmp_path: pathlib.Path) -> None:
    """The box's own mark stops a container test there; without the mark it runs."""
    assert podman_missing(tmp_path / "no-mark") == ""
    seen = _box(tmp_path)("ls /run/.containerenv", cwd=_tree(tmp_path), env=os.environ, timeout=60)
    assert seen.returncode == 0, seen.stderr
    mark = tmp_path / "mark"
    mark.touch()
    assert "inside a container" in podman_missing(mark)


@needs_podman
def test_a_test_inside_the_box_can_tell_it_is_in_one(tmp_path: pathlib.Path) -> None:
    """The tests that start a container skip there, for a box cannot start another."""
    done = _box(tmp_path)(f"test -e {CONTAINER_MARK}", cwd=_tree(tmp_path), env=os.environ, timeout=60)

    assert done.returncode == 0, done.stderr
