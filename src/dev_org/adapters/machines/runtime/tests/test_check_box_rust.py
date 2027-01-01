"""The sealed check box can build a Rust project and shows nothing else of home (issue #3153)."""

from __future__ import annotations

import operator
import os
import pathlib
import shutil

import pytest
from tests.podman_needed import needs_podman

from dev_org.adapters.machines.runtime.check_box import CheckBox

_RUSTUP = pathlib.Path("~/.rustup").expanduser()

#: The real toolchain folder is read at import, from the real home (issue #5168).
pytestmark = pytest.mark.real_home
_CARGO = shutil.which("cargo")


def _box(tmp_path: pathlib.Path, keys: pathlib.Path) -> CheckBox:
    """A box that must keep the keys folder out."""
    return CheckBox(git_dir=tmp_path / "no-git", forbidden=(keys,))


def _home(tmp_path: pathlib.Path) -> pathlib.Path:
    """A hub home with a toolchain, a crate cache, a publish token and a keys folder."""
    home = tmp_path / "home"
    for folder in ("cargo/bin", "cargo/registry", "cargo/git", "rustup/toolchains", ".ssh", "keys"):
        (home / folder).mkdir(parents=True)
    (home / "cargo/bin/cargo").write_text("#!/bin/sh\necho cargo 1.0.0-fake\n")
    (home / "cargo/bin/cargo").chmod(0o755)
    (home / "cargo/credentials.toml").write_text("token = 'SECRET'")
    (home / "keys/app-key.pem").write_text("SECRET KEY")
    return home


def _env(home: pathlib.Path, scratch: pathlib.Path) -> dict[str, str]:
    """What the hub hands a check: its own home and tool folders."""
    path = f"{home / 'cargo/bin'}:/usr/bin:/bin"
    return {"HOME": str(home), "CARGO_HOME": str(home / "cargo"), "RUSTUP_HOME": str(home / "rustup")} | {
        "PATH": path,
        "TMPDIR": str(scratch),
    }


def test_the_box_shows_only_the_named_parts_of_the_hub_home(tmp_path: pathlib.Path) -> None:
    """Toolchain and crate cache are shown, the token, the keys and the rest of home are not."""
    home = _home(tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    tree = tmp_path / "tree"
    tree.mkdir()
    box = _box(tmp_path, home / "keys")

    build = operator.methodcaller(
        "_args", "n", root=tmp_path, cwd=tree, env=_env(home, scratch), timeout=None
    )
    args = build(box)

    shown = {args[i + 1] for i, arg in enumerate(args) if arg == "--volume"}
    in_home = {item for item in shown if item.startswith(str(home))}
    assert in_home == {
        f"{home}/cargo/bin:{home}/cargo/bin:ro",
        f"{home}/rustup:{home}/rustup:ro",
        f"{home}/cargo/registry:{home}/cargo/registry:O",
        f"{home}/cargo/git:{home}/cargo/git:O",
    }
    assert "CARGO_NET_OFFLINE=true" in args


@needs_podman
def test_cargo_runs_in_the_box_and_its_cache_writes_are_dropped(tmp_path: pathlib.Path) -> None:
    """A toolchain outside ``/usr`` runs, and a crate the check downloads never reaches the hub."""
    home = _home(tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    tree = tmp_path / "tree"
    tree.mkdir()
    registry = home / "cargo/registry"
    command = f"cargo --version && touch {registry}/planted && ls {registry} && ! ls {home}/keys {home}/.ssh"

    done = _box(tmp_path, home / "keys")(command, cwd=tree, env=_env(home, scratch), timeout=60)

    assert done.returncode == 0, done.stderr
    assert "cargo 1.0.0-fake" in done.stdout
    assert "planted" in done.stdout
    assert not (registry / "planted").exists()


@needs_podman
@pytest.mark.skipif(_CARGO is None or not _RUSTUP.is_dir(), reason="no rustup toolchain on this machine")
def test_the_machines_own_rust_toolchain_answers_in_the_box(tmp_path: pathlib.Path) -> None:
    """The hub's real ``cargo`` under the home folder runs inside the box."""
    tree = tmp_path / "tree"
    tree.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = dict(os.environ) | {"TMPDIR": str(scratch)}

    done = _box(tmp_path, tmp_path / "keys")("cargo --version", cwd=tree, env=env, timeout=120)

    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("cargo ")
