"""The ``init`` command: set up a hub for one project on this machine (ADR-DEV-030).

``dev-org init --hub <project>`` is the first proof of ADR-DEV-030: it turns
this machine into a project hub serving exactly one project (DEL-R9), with
its own log store and a second copy of that log that a later ``reconstruct``
can rebuild from. It writes a hub manifest (``dev-org.hub-manifest.v1``)
under the config folder naming the one project, the store and the copy, then
creates the log store and its replica on disk, ready for the hub's loop and
deliveries. Running it on a machine other than the owner's laptop is what
lets a project keep delivering while the laptop is off.

A second ``--hub`` run for a different project is refused: one hub serves one
project (DEL-R9), so the manifest keeps whichever project was set up first.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.core.log import FileLogStore
from dev_org.state import forms, replica

if TYPE_CHECKING:
    import argparse


def init(args: argparse.Namespace) -> int:
    """Set up a hub for one project with its own log store and a copy of it.

    ``--hub <project>`` writes the hub manifest under the config folder and
    creates the project's log store and its replica under the state folder, so
    the machine is ready to deliver that one project with its own log. A
    second project is refused, because one hub serves one project (DEL-R9).
    """
    hub_project = getattr(args, "hub", None)
    if hub_project is None:
        raise cli_shell.usage(
            "init needs --hub <project>",
            why="this generation's init is the one way to set a project hub up",
            next_step="dev-org init --hub <owner/name>",
        )
    _set_up_hub(project=str(hub_project).strip())
    return int(cli_shell.Exit.OK)


def _set_up_hub(*, project: str) -> dict[str, str]:
    """Write the hub manifest and create the log store and its replica.

    The state folder is where the hub's own history lives; the config folder
    is where the manifest names it. Both folders are dev-org's canonical
    places (DEL-R28), so every later process reads the same layout.
    """
    if not project or "/" not in project:
        raise cli_shell.failed(
            "a hub project is named owner/name",
            why="one hub serves one project, named as on the board",
            next_step="dev-org init --hub <owner/name>",
        )
    config_dir = service.CONFIG_DIR
    state_dir = forms.state_dir()
    existing = replica.read_hub_manifest(config_dir)
    if existing is not None and existing["project"] != project:
        raise cli_shell.failed(
            "this machine is already a hub for another project",
            why=f"one hub serves one project (DEL-R9); it already serves {existing['project']}",
            next_step="run a hub on its own machine or use that project",
        )
    manifest = replica.write_hub_manifest(config_dir=config_dir, log_dir=state_dir, project=project)
    log_store = FileLogStore(manifest["log"])
    log_store.place.mkdir(parents=True, exist_ok=True)
    replica_state_path = replica.replica_path(state_dir)
    replica_state_path.parent.mkdir(parents=True, exist_ok=True)
    cli_shell.result(f"hub for {project} ready: log {manifest['log']}, copy {manifest['replica']}")
    return manifest


__all__ = ["_set_up_hub", "init"]
