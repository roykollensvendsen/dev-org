"""The sealed box a delivery's local checks run in (issue #2597).

A check runs code an engine wrote, perhaps on a rented machine, so it must
not reach the hub's keys or the network. Each check gets one rootless Podman
container that ends with it. The box sees only what is named here: the
machine's own programs read-only, the delivery's working copy, its scratch
folder, and throw-away views of the repository's git folder and the package
cache. Everything else in the hub's home folder does not exist inside it.

The box has no image to pull: its root is an empty folder with the machine's
``/usr`` in it, so the checks use the same tools as before. A box that cannot
be made is a failed check; the check never runs outside it instead.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.machines.runtime.podman import RuntimeProfile, limit_args
from dev_org.adapters.machines.runtime.tools import require_tool

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

#: The status Podman itself uses for "the container could not be started".
BOX_FAILED = 125

#: How long past a check's own limit Podman waits before it ends the box
#: itself, for the case where the hub died and no longer ends it.
_ORPHAN_GRACE_S = 60

#: How long removing a box may take. An unbounded removal that hung after a
#: timed-out check left a delivery silent for good (issue #5159).
REMOVE_BOUND_S = 60

#: Variables a check may see. A list of what is let in, because a secret with
#: an unknown name would slip through a list of what is kept out.
_ENV_NAMES = frozenset(
    {
        "PATH",
        "HOME",
        "LANG",
        "LANGUAGE",
        "TZ",
        "TMPDIR",
        "TMP",
        "GH_CONFIG_DIR",
        "CARGO_HOME",
        "RUSTUP_HOME",
        "RUSTUP_TOOLCHAIN",
    }
)
_ENV_PREFIXES = ("LC_", "UV_", "XDG_CONFIG_", "XDG_STATE_", "XDG_DATA_", "XDG_CACHE_", "DEVORG_", "PYTEST_")

#: The machine's settings a program needs to start: libraries, certificates, time.
_ETC = (
    "alternatives",
    "ca-certificates",
    "ld.so.cache",
    "localtime",
    "pki/tls",
    "ssl/certs",
    "ssl/openssl.cnf",
)

#: The top folders that on most machines are links into ``/usr``.
_TOP = ("bin", "sbin", "lib", "lib64")

#: The first process of the box stays a shell that collects ended processes,
#: so a check that waits for an orphan to disappear sees it disappear.
_FIRST_PROCESS = 'sh -c "$1"; exit $?'


class BoxRefusedError(RuntimeError):
    """The box would have shown a check something it must not see."""


@dataclass(frozen=True)
class _Mount:
    """One folder or file shown in the box at its own path: ``ro``, ``rw`` or ``O`` (throw-away)."""

    source: Path
    mode: str
    target: Path | None = None

    def args(self) -> list[str]:
        return ["--volume", f"{self.source}:{self.target or self.source}:{self.mode}"]


def _box_env(env: Mapping[str, str]) -> dict[str, str]:
    """The variables the check sees, with the package tool told it has no network.

    The terminal type is fixed: a check has no terminal, and the hub's own
    says only where the operator happened to start it.
    """
    kept = {
        name: value for name, value in env.items() if name in _ENV_NAMES or name.startswith(_ENV_PREFIXES)
    }
    return kept | {
        "UV_OFFLINE": "1",
        "UV_LINK_MODE": "copy",
        "CARGO_NET_OFFLINE": "true",
        "TERM": "xterm-256color",
    }


def _machine_mounts() -> Iterator[_Mount]:
    """The machine's own programs, read-only."""
    yield _Mount(Path("/usr"), "ro")
    for name in _TOP:
        folder = Path("/", name)
        if folder.is_dir() and not folder.is_symlink():
            yield _Mount(folder, "ro")
    for name in _ETC:
        entry = Path("/etc", name)
        if entry.exists():
            yield _Mount(entry.resolve(), "ro", entry)
    uv = shutil.which("uv")
    if uv and not uv.startswith("/usr/"):
        yield _Mount(Path(uv).resolve(), "ro", Path(uv))
    pythons = Path("~/.local/share/uv/python").expanduser()
    if pythons.is_dir():
        yield _Mount(pythons, "ro")


def _home_folder(env: Mapping[str, str], name: str, default: str) -> Path:
    """A tool's home folder: the one the variable names, or the usual one."""
    return Path(env.get(name) or Path(default).expanduser())


def _rust_mounts(env: Mapping[str, str]) -> Iterator[_Mount]:
    """A Rust toolchain outside ``/usr``: its programs read-only, its package cache throw-away.

    Only the named parts of the cargo folder are shown, never the folder
    itself: it may hold the token that publishes crates.
    """
    cargo = _home_folder(env, "CARGO_HOME", "~/.cargo")
    rustup = _home_folder(env, "RUSTUP_HOME", "~/.rustup")
    if not (cargo / "bin").is_dir():
        return
    yield _Mount(cargo / "bin", "ro")
    if rustup.is_dir():
        yield _Mount(rustup, "ro")
    for cache in ("registry", "git"):
        if (cargo / cache).is_dir():
            yield _Mount(cargo / cache, "O")


def _make_root(root: Path) -> None:
    """An empty root folder whose program folders link the way the machine's do."""
    (root / "etc").mkdir()
    for name in _TOP:
        folder = Path("/", name)
        if folder.is_symlink():
            (root / name).symlink_to(str(folder.readlink()).lstrip("/"))


class CheckBox:
    """Run a delivery's checks in a Podman container without network or keys."""

    def __init__(self, *, git_dir: Path, forbidden: tuple[Path, ...], command: str = "podman") -> None:
        """Bind the box to the hub's own git folder and the folders it must never show.

        ``git_dir`` comes from the caller, never from the working copy: the
        engine can write the working copy, and could name any folder there.
        """
        self.git_dir = git_dir
        self.forbidden = forbidden
        self.command = command

    def __call__(
        self, command: str, *, cwd: Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        """Run one check in a box of its own; a box that cannot be made is a failed check.

        Raises ``subprocess.TimeoutExpired`` when the check outruns
        ``timeout``; the box and all it runs are gone by then. Raises
        ``dev_org.adapters.machines.runtime.tools.ToolMissingError`` before any box is made when the program
        the
        check starts is not on its ``PATH`` (issue #3230).
        """
        require_tool(command, env.get("PATH") or os.defpath)
        name = f"devorg-check-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory(prefix="devorg-box-") as folder:
            root = Path(folder)
            try:
                _make_root(root)
                args = self._args(name, root=root, cwd=cwd, env=env, timeout=timeout)
                return subprocess.run(  # noqa: S603 - podman, with arguments built here
                    [*args, "sh", "-c", _FIRST_PROCESS, "check", command],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=timeout,
                )
            except (OSError, BoxRefusedError) as error:
                reason = f"the check did not run: its sealed box could not be made: {error}"
                return subprocess.CompletedProcess(command, BOX_FAILED, "", reason)
            finally:
                self._remove(name)

    def _remove(self, name: str) -> None:
        """End the box if it still runs; a box already gone is fine."""
        if shutil.which(self.command) is None:
            return
        try:
            subprocess.run(  # noqa: S603 - podman, with a name made here
                [self.command, "rm", "--force", "--ignore", "--time", "0", name],
                capture_output=True,
                check=False,
                timeout=REMOVE_BOUND_S,
            )
        except subprocess.TimeoutExpired:
            return  # Podman's own --timeout ends the box; the delivery goes on

    def _args(
        self, name: str, *, root: Path, cwd: Path, env: Mapping[str, str], timeout: float | None
    ) -> list[str]:
        """The whole ``podman run`` line up to the root folder."""
        profile = RuntimeProfile(
            workspace=str(cwd),
            image=f"{root}:O",
            cpu_limit=str(os.cpu_count() or 1),
            memory_limit="8g",
            pids_limit=4096,
        )
        args = [self.command, "run", "--rm", "--name", name, *limit_args(profile)]
        args += ["--userns", "keep-id", "--security-opt", "label=disable", "--workdir", str(cwd)]
        if timeout is not None:
            args += ["--timeout", str(int(timeout) + _ORPHAN_GRACE_S)]
        for mount in [*_machine_mounts(), *_rust_mounts(env), *self._delivery_mounts(cwd, env)]:
            self._refuse_forbidden(mount.source)
            args += mount.args()
        for key, value in _box_env(env).items():
            args += ["--env", f"{key}={value}"]
        return [*args, "--rootfs", profile.image]

    def _delivery_mounts(self, cwd: Path, env: Mapping[str, str]) -> Iterator[_Mount]:
        """The working copy and scratch to write in, and throw-away views of what the hub shares.

        The git folder and the package cache are shared with the hub, so what
        a check writes there is dropped: a planted git hook or package would
        otherwise run on the hub later. The working copy's ``.git`` file is
        read-only for the same reason.
        """
        yield _Mount(cwd, "rw")
        link = cwd / ".git"
        if link.is_file() and not link.is_symlink():
            yield _Mount(link, "ro")
        if self.git_dir.is_dir() and self.git_dir != link:
            yield _Mount(self.git_dir, "O")
        cache = Path(env.get("UV_CACHE_DIR", ""))
        if cache.is_absolute() and cache.is_dir():
            yield _Mount(cache, "O")
        scratch = env.get("TMPDIR")
        if scratch and Path(scratch) != Path("/tmp"):  # noqa: S108 - the box has a /tmp of its own
            yield _Mount(Path(scratch), "rw")

    def _refuse_forbidden(self, source: Path) -> None:
        """Refuse a folder that is, holds, or lies in a forbidden one, links followed."""
        real = source.resolve()
        for folder in self.forbidden:
            kept = folder.resolve()
            if real.is_relative_to(kept) or kept.is_relative_to(real):
                msg = f"{source} would show the check {folder}"
                raise BoxRefusedError(msg)
