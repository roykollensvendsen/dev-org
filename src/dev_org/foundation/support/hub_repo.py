"""The one repository a hub's live loop works on (t-GH-912).

A hub serves exactly one project (DEL-R60, ADR-DEV-030), and ``dev-org init``
writes that project into the ``[project] repository`` setting. The live loop
reads it here; without it, the loop keeps working on dev-org's own repository.
Kept out of the service module, which may not grow (MOD-R5).
"""

from __future__ import annotations

import tomllib

from dev_org.foundation.state import forms

#: The repository the loop works on when the settings name none.
DEFAULT_REPOSITORY = "roykollensvendsen/dev-org"


def hub_repository() -> str:
    """The ``[project] repository`` of the settings, else dev-org's own.

    Read on every call from the settings folder of DEL-R28, so a hub pointed
    at by ``DEVORG_CONFIG_DIR`` names its own project. A missing or unreadable
    file, or a value that is not a non-empty string, yields the default.
    """
    try:
        with (forms.config_dir() / "config.toml").open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return DEFAULT_REPOSITORY
    project = data.get("project")
    value = project.get("repository") if isinstance(project, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else DEFAULT_REPOSITORY
