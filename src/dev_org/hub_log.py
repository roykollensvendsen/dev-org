"""Which log store a hub writes: the plain one, or one copied as written (t-GH-913).

A hub's settings may name a second folder in ``[log] copy`` (DEL-R60,
ADR-DEV-030); every append is then copied there. This composition choice
reads the setting and picks the store; the core knows only how to copy.
Kept out of the service module, which may not grow (MOD-R5).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.log import FileLogStore
from dev_org.core.log_copy import CopiedLogStore
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime


def copy_place() -> Path | None:
    """The ``[log] copy`` folder of the settings, or None when none is named."""
    try:
        with (forms.config_dir() / "config.toml").open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return None
    log = data.get("log")
    value = log.get("copy") if isinstance(log, dict) else None
    return Path(value.strip()).expanduser() if isinstance(value, str) and value.strip() else None


def log_store(
    place: str | Path | None = None, *, clock: Callable[[], datetime] | None = None
) -> FileLogStore:
    """The store at ``place``, copied to the ``[log] copy`` folder when one is named."""
    copy = copy_place()
    return FileLogStore(place, clock=clock) if copy is None else CopiedLogStore(place, copy, clock=clock)
