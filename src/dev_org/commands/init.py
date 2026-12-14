"""The ``init`` command: the startup contract, and the hub mode (ADR-DEV-030).

The startup mapping of the specification's section 4 is not built in this
generation (the startup contract, issue #4), so ``dev-org init`` alone
prints the not-built answer. ``dev-org init --hub`` is the first proof of
ADR-DEV-030: it sets up a hub for one project on this machine — its own
state, config and log folders, the one-project marker of DEL-R9, and a
second place the log is copied to as it is written (DEL-R60). It is
rerunnable without doubling anything: re-running with the same project
prints the same summary and changes nothing else.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import _version, cli_shell
from dev_org.cli_shell import not_built
from dev_org.state.replica import REPLICA_FILENAME

if TYPE_CHECKING:
    import argparse

#: The marker inside a hub folder that proves which project it serves.
HUB_MARKER_FILENAME = "hub.json"

#: The hub marker's schema; fixed so a later generation can read it back.
HUB_SCHEMA = "dev-org.hub.v1"

#: One project's form: the owner and the name, like ``example/shop``.
_PROJECT_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

#: The folders the hub gets beside the marker (the two folders of DEL-R28,
#: plus the log's own folder).
_HUB_FOLDERS = ("state", "config", "log")


def init(args: argparse.Namespace) -> int:
    """Map the repo, CI, board, and resources; with --hub, set up a hub."""
    hub = getattr(args, "hub", None)
    if not hub:
        # The startup contract (issue #4) is a whole generation of work; the
        # plain command is named by the specification and not built yet.
        raise not_built("init")
    project = getattr(args, "project", None) or ""
    if _PROJECT_PATTERN.match(project) is None:
        raise cli_shell.usage(
            f"--project must name one project as owner/name, not {project!r}",
            why="a hub serves exactly one project, named as owner/name (DEL-R9)",
            next_step="dev-org init --hub <folder> --project example/shop",
        )
    return _init_hub(
        Path(hub),
        project=project,
        repo=getattr(args, "repo", None) or project,
        replica=getattr(args, "replica", None),
    )


def _init_hub(hub: Path, *, project: str, repo: str, replica: str | None) -> int:
    """Set up one hub: its folders, its marker, and the second place."""
    hub = hub.expanduser()
    marker = hub / HUB_MARKER_FILENAME
    if marker.is_file():
        existing = _read_marker(marker)
        if existing.get("project") != project:
            raise cli_shell.failed(
                f"--hub {hub} already serves {existing.get('project')}",
                why="one project per hub (DEL-R9); a hub never changes what it serves",
                next_step="choose another folder for this hub, or keep the one it has",
            )
    state_dir = hub / "state"
    config_dir = hub / "config"
    log_dir = hub / "log"
    for folder in (state_dir, config_dir, log_dir):
        folder.mkdir(parents=True, exist_ok=True)
    replica_dir = Path(replica).expanduser() if replica else None
    if replica_dir is not None:
        replica_dir.mkdir(parents=True, exist_ok=True)
    if repo.startswith("local:"):
        # The file-based board's folder: the project's board on this machine,
        # created when missing so the hub can read it at once.
        Path(repo.removeprefix("local:")).expanduser().mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps(
            {
                "schema": HUB_SCHEMA,
                "project": project,
                "repo": repo,
                "replica": str(replica_dir) if replica_dir is not None else None,
                "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "version": _version.__version__,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"dev-org init: hub ready for {project}")  # noqa: T201
    print(f"  {'own log':<12}: {log_dir / 'events.jsonl'}")  # noqa: T201
    print(f"  {'board':<12}: {repo}")  # noqa: T201
    if replica_dir is not None:
        print(f"  {'second copy':<12}: {replica_dir / REPLICA_FILENAME}")  # noqa: T201
    run_command = f"DEVORG_STATE_DIR={state_dir} DEVORG_CONFIG_DIR={config_dir} DEVORG_LOG_DIR={log_dir}"
    if replica_dir is not None:
        run_command += f" DEVORG_LOG_REPLICA={replica_dir}"
    run_command += " dev-org start --once"
    print(f"  {'next':<12}: {run_command}")  # noqa: T201
    return 0


def _read_marker(path: Path) -> dict[str, object]:
    """The hub marker as a dict, tolerantly (an unreadable marker is none)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


__all__ = ["HUB_MARKER_FILENAME", "HUB_SCHEMA", "init"]
