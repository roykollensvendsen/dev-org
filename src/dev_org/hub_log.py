"""The hub's log store, copied to a second folder when the settings ask (t-GH-913).

DEL-R60 and ADR-DEV-030: a hub's log is copied to another place as it is
written. The ``[log] copy`` setting of the hub's settings file names that
folder; this composition root reads it and picks the store. Kept out of
the service module, which may not grow (MOD-R5).
"""

from __future__ import annotations

import pathlib
import tomllib

from dev_org.core.log import FileLogStore
from dev_org.core.log_copy import CopiedLogStore
from dev_org.state import forms


def log_copy_place() -> pathlib.Path | None:
    """The ``[log] copy`` folder of the settings, or None when none is named.

    A relative folder is read from the settings folder. A missing or
    unreadable settings file, or a value that is not a non-empty string,
    names no copy.
    """
    config = forms.config_dir()
    try:
        with (config / "config.toml").open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return None
    table = data.get("log")
    value = table.get("copy") if isinstance(table, dict) else None
    if not isinstance(value, str) or not value.strip():
        return None
    return config / pathlib.Path(value.strip()).expanduser()


def hub_log_store(place: str | pathlib.Path | None = None) -> FileLogStore:
    """The log store at ``place``, copying as it writes when a copy is set."""
    copy = log_copy_place()
    if copy is None:
        return FileLogStore(place)
    return CopiedLogStore(place, copy)
