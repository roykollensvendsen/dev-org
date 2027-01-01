"""The local checks' environment, without the hub's credentials (issue #273).

A delivery's checks run code the engine wrote. That code must never reach the
hub's keys: the GitHub token or App key, a model key, or the database address.
This file builds the checks' environment from the hub's own with every such
variable removed, and gives the checks a home folder of their own inside the
attempt, so ``~/.config/dev-org`` resolves to an empty folder there instead
of the hub's settings (security-review S3, DEL-R26, DEL-R31).

This is isolation by name. A process that names the hub's folder by its
absolute path is stopped by the sealed box a real delivery's checks run in,
where that folder does not exist (issue #2597, ``dev_org.adapters.machines.runtime.check_box``).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Variables that are a hub credential by name, whatever their value.
CREDENTIAL_NAMES = frozenset(
    {
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "DATABASE_URL",
        "PGPASSWORD",
        "SSH_AUTH_SOCK",
    }
)

#: Endings that mark a variable as a secret: model keys, App keys, tokens.
CREDENTIAL_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_PRIVATE_KEY", "_KEY_PATH", "_DSN")

#: Beginnings that mark a variable as the hub's own settings or keys.
CREDENTIAL_PREFIXES = ("DEV_ORG_APP_", "DEV_ORG_DATABASE", "DEV_ORG_DB")


def is_credential(name: str) -> bool:
    """Whether an environment variable's name marks it as a hub credential."""
    upper = name.upper()
    if upper in CREDENTIAL_NAMES:
        return True
    return upper.endswith(CREDENTIAL_SUFFIXES) or upper.startswith(CREDENTIAL_PREFIXES)


def without_credentials(env: Mapping[str, str]) -> dict[str, str]:
    """The environment with every hub credential removed."""
    return {name: value for name, value in env.items() if not is_credential(name)}


def checks_environment(base: Mapping[str, str], *, sandbox: Path) -> dict[str, str]:
    """The checks' environment: no credential, and a home inside the sandbox.

    The uv cache keeps pointing at the hub's own cache, so the checks do not
    download every package again; a cache holds packages, never a key.
    The engine's attempt mark is left out too: the checks are not an engine
    session, so a test of a deciding command runs as the operator's would
    (DEL-R23, issue #5393).
    """
    env = without_credentials(base)
    env.pop(ATTEMPT_ENV, None)
    home = sandbox / "home"
    home.mkdir(parents=True, exist_ok=True)
    real_home = base.get("HOME") or str(Path("~").expanduser())
    env.setdefault("UV_CACHE_DIR", str(Path(real_home) / ".cache" / "uv"))
    env["HOME"] = str(home)
    env["GH_CONFIG_DIR"] = str(home / ".config" / "gh")
    return env
