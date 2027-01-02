"""The keeper's login service: bring the loop back after the hub restarts (DEL-R16, DEL-R17).

The keeper (``keeper.py``) starts a lost loop, but only while something runs
``dev-org keep``. This module writes a systemd user service that runs it at
login, and at boot when the operator's user lingers, so a restart of the hub
brings the loop back unless a stop request is in place. The keeper itself
honours the stop marker; the service only starts the keeper.

The service names the installed program, never a development checkout
(DEL-R35): a copy that runs from a checkout writes nothing. The file is
written once, and again only when its text changed, for example after an
upgrade moved the installed program.
"""

from __future__ import annotations

import pathlib
import sys

from dev_org.foundation.state import forms
from dev_org.service.loop.loop_control import install_copy

#: The folders an installer puts a Python package in; a checkout's source lies elsewhere.
INSTALL_FOLDERS = frozenset({"site-packages", "dist-packages"})

#: The service's file name in the user's service folder.
SERVICE_NAME = "dev-org-keeper.service"

#: The target whose start starts the service: the user's own session.
WANTED_BY = "default.target"


def service_path(folder: pathlib.Path | None = None) -> pathlib.Path:
    """Where the keeper's service file lies: the user's own service folder."""
    return (folder or forms.user_service_dir()) / SERVICE_NAME


def keep_command(python: pathlib.Path) -> list[str]:
    """The command the service runs: the installed program's ``dev-org keep``."""
    return [str(python), "-m", "dev_org.cli", "keep"]


def unit_text(python: pathlib.Path) -> str:
    """The service's text, running ``dev-org keep`` with the given installed Python.

    ``keep`` refuses with exit 3 while the log cannot be reached, as it may be
    just after a boot, so systemd tries again every 30 s and never gives up.
    """
    command = " ".join(keep_command(python))
    return (
        "[Unit]\n"
        "Description=dev-org keeper: starts a lost loop again (DEL-R17)\n"
        "StartLimitIntervalSec=0\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={command}\n"
        "Restart=on-failure\n"
        "RestartSec=30\n"
        "\n"
        "[Install]\n"
        f"WantedBy={WANTED_BY}\n"
    )


def write_if_changed(path: pathlib.Path, text: str) -> bool:
    """Write ``text`` to ``path`` unless it already holds it; says whether it wrote."""
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def enable(path: pathlib.Path) -> None:
    """Link the service into its target's folder, as ``systemctl --user enable`` does."""
    wants = path.parent / f"{WANTED_BY}.wants"
    wants.mkdir(parents=True, exist_ok=True)
    link = wants / path.name
    if link.is_symlink() and link.readlink() == path:
        return
    link.unlink(missing_ok=True)
    link.symlink_to(path)


def runs_installed(package_dir: pathlib.Path | None = None) -> bool:
    """Whether the package folder lies in an installer's folder, asked without git.

    ``dev-org start`` starts no process (CLI-R26), so this reads only the path:
    an installed copy lies under ``site-packages``, a checkout's source does not.
    """
    folder = package_dir or install_copy.PACKAGE_DIR
    return not INSTALL_FOLDERS.isdisjoint(folder.resolve().parts)


def installed_python(package_dir: pathlib.Path | None = None) -> pathlib.Path | None:
    """The Python of the installed program this process runs, or None from a checkout.

    The answer is read from where the package lies, never by asking git, so
    ``dev-org start`` starts no child process to find it (CLI-R26).
    """
    if not runs_installed(package_dir):
        return None
    return pathlib.Path(sys.executable)


def ensure_service(
    python: pathlib.Path | None = None, folder: pathlib.Path | None = None
) -> pathlib.Path | None:
    """Write and enable the keeper's service; returns its path, or None from a checkout.

    ``python`` defaults to the running installed program (DEL-R35).
    """
    chosen = python if python is not None else installed_python()
    if chosen is None:
        return None
    path = service_path(folder)
    write_if_changed(path, unit_text(chosen))
    enable(path)
    return path


__all__ = [
    "SERVICE_NAME",
    "ensure_service",
    "installed_python",
    "keep_command",
    "runs_installed",
    "service_path",
    "unit_text",
    "write_if_changed",
]
