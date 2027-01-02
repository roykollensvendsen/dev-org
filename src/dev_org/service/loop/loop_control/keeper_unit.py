"""The user service that starts the loop keeper at login or boot (DEL-R17, OD-DEL-7).

The keeper brings a lost loop back, but only while it runs itself; after a
restart of the hub, the operator's user service starts it again. This module
names that service once: its file, its name and the command that turns it on.
It only reads: whether the file is there, and whether the service is enabled,
which systemd records as a link in a ``*.wants`` folder beside the file. It
never runs ``systemctl``, so a check that asks changes nothing on the machine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from pathlib import Path

#: The keeper's service, as systemd names it.
UNIT_NAME = "dev-org-keeper.service"

#: The command that enables the service and starts the keeper now.
ENABLE_COMMAND = f"systemctl --user enable --now {UNIT_NAME}"


def unit_path(folder: Path | None = None) -> Path:
    """Where the keeper's service file lives: the user's own service folder."""
    return (folder or forms.user_service_dir()) / UNIT_NAME


def is_installed(folder: Path | None = None) -> bool:
    """Whether the keeper's service file is in place."""
    return unit_path(folder).is_file()


def is_enabled(folder: Path | None = None) -> bool:
    """Whether a target wants the keeper's service, so it starts at login or boot."""
    root = folder or forms.user_service_dir()
    return root.is_dir() and any(wants.exists() for wants in root.glob(f"*.wants/{UNIT_NAME}"))


__all__ = ["ENABLE_COMMAND", "UNIT_NAME", "is_enabled", "is_installed", "unit_path"]
