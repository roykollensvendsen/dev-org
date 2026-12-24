"""The ``init`` command: set a project hub up in one folder.

The slice t-GH-911 builds one command only: ``dev-org init --hub DIR`` makes
a hub's own folders and settings in ``DIR``. Plain ``dev-org init`` (with no
``--hub``) stays not built — the start-up mapping the spec names is the rest
of the startup contract, out of scope here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.cli_shell import not_built
from dev_org.hub_init import hub_init

if TYPE_CHECKING:
    import argparse


def init(args: argparse.Namespace) -> int:
    """Set one project hub up in a folder, or say plain init is not built yet.

    ``dev-org init --hub DIR`` gives the hub its own two dev-org folders and
    its project settings inside ``DIR`` and prints the two environment
    settings that point a dev-org at it (DEL-R60). Without ``--hub`` the
    startup mapping the specification names is still the part of ``init`` the
    startup contract keeps out of scope, so plain ``dev-org init`` stays not
    built (CLI-R32).
    """
    hub = getattr(args, "hub", None)
    if not hub:
        del args  # the rest of init (the startup contract) stays not built
        raise not_built("init")
    return hub_init(
        hub,
        project=getattr(args, "project", "") or "",
        engine=getattr(args, "engine", "") or "opencode",
        model=getattr(args, "model", "") or "",
        log_copy=getattr(args, "log_copy", "") or "",
    )
