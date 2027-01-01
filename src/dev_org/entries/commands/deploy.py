"""The ``deploy`` command: set up or upgrade a hub on another machine over SSH (issue #1433).

``dev-org deploy <ssh-host> --repo <owner/name>`` does what took a morning
of hand steps on 17 December: it clones dev-org on the host, gives the hub
its own folders and config under ``~/dev-org-hub/<name>``, copies the GitHub
App key, and starts ``dev-org work --loop`` as a user service, so the loop
starts again by itself after the machine restarts. On a host that already
has the hub it runs ``dev-org upgrade`` there instead, and leaves the config
and the trace as they are. What it asks of the host is the core's contract
(:mod:`dev_org.model.contracts.adapter_contracts.host`); how it is reached is not known here.
"""

from __future__ import annotations

import importlib
import os
import pathlib
import shlex
import sys
from typing import TYPE_CHECKING

from dev_org.service.hosts.host_choice import remote_machine

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.model.contracts.adapter_contracts.host import RemoteMachine, RemoteRan

#: The key file's name in a hub's config folder, as dev_org.settings names it.
KEY_FILE_NAME = "dev-org-app.pem"

#: Where dev-org's own code is cloned from when ``--source`` is not given.
DEFAULT_SOURCE = "https://github.com/roykollensvendsen/dev-org.git"
#: The folder under the host's home that holds every hub, one subfolder per project.
HUBS_DIR = "dev-org-hub"
#: The first config a new hub gets: one lane, as the first second machine had.
FIRST_CONFIG = "[limits]\nrunning_at_once = 1\n"


def hub_name(repo: str) -> str:
    """The hub's folder name: the repository's name, without its owner."""
    return repo.rstrip("/").rsplit("/", 1)[-1]


def service_name(name: str) -> str:
    """The user service that runs the hub's loop."""
    return f"dev-org-hub-{name}.service"


def unit_file(repo: str, name: str) -> str:
    """The systemd user unit that runs the hub's loop and starts it again after a restart."""
    hub = f"%h/{HUBS_DIR}/{name}"
    return (
        "[Unit]\n"
        f"Description=dev-org hub for {repo}\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        f"Environment=DEVORG_CONFIG_DIR={hub}/config\n"
        f"Environment=DEVORG_STATE_DIR={hub}/state\n"
        f"Environment=PATH=%h/.local/bin:{hub}/dev-org/.venv/bin:/usr/local/bin:/usr/bin:/bin\n"
        f"WorkingDirectory={hub}\n"
        f"ExecStart={hub}/dev-org/.venv/bin/dev-org work --loop --interval 60 --repo {repo}\n"
        "Restart=on-failure\n"
        "RestartSec=30\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _hub(name: str) -> str:
    return f'"$HOME/{HUBS_DIR}/{name}"'


def install_script(name: str, source: str, app_id: str) -> str:
    """The script that clones dev-org on the host and gives the hub its folders and config.

    A config or key file already on the host is kept as it is.
    """
    hub = _hub(name)
    keys = shlex.quote(f"GITHUB_APP_ID={app_id}\n")
    config = shlex.quote(FIRST_CONFIG)
    return (
        'export PATH="$HOME/.local/bin:$PATH"\n'
        f"hub={hub}\n"
        'mkdir -p "$hub/config" "$hub/state"\n'
        f'[ -d "$hub/dev-org/.git" ] || git clone --quiet {shlex.quote(source)} "$hub/dev-org"\n'
        'cd "$hub/dev-org" && uv sync --all-extras --quiet\n'
        f'[ -e "$hub/config/keys.env" ] || printf %s {keys} > "$hub/config/keys.env"\n'
        f'[ -e "$hub/config/config.toml" ] || printf %s {config} > "$hub/config/config.toml"\n'
    )


def upgrade_script(name: str) -> str:
    """The script that upgrades a hub in place with its own ``dev-org upgrade``."""
    hub = _hub(name)
    return (
        'export PATH="$HOME/.local/bin:$PATH"\n'
        f"hub={hub}\n"
        'export DEVORG_CONFIG_DIR="$hub/config" DEVORG_STATE_DIR="$hub/state"\n'
        '"$hub/dev-org/.venv/bin/dev-org" upgrade --checkout "$hub/dev-org"\n'
    )


def service_script(repo: str, name: str) -> str:
    """The script that writes the user service, lets it outlive the login, and starts it."""
    unit = service_name(name)
    return (
        'mkdir -p "$HOME/.config/systemd/user"\n'
        f"cat > \"$HOME/.config/systemd/user/{unit}\" <<'UNIT'\n"
        f"{unit_file(repo, name)}"
        "UNIT\n"
        'loginctl enable-linger "$(id -un)" || echo "could not keep user services running after logout"\n'
        "systemctl --user daemon-reload\n"
        f"systemctl --user enable --now {unit}\n"
    )


def has_hub(host: RemoteMachine, name: str) -> bool:
    """True when the host already has this hub's dev-org checkout."""
    return host.script(f"test -d {_hub(name)}/dev-org/.git\n").code == 0


def _steps(steps: list[tuple[str, Callable[[], RemoteRan]]], done: str) -> int:
    """Run each step in order; stop at the first that fails and say which and why."""
    for step, run in steps:
        ran = run()
        if ran.code != 0:
            sys.stdout.write(f"dev-org deploy: {step} failed: {ran.out or 'no reason given'}\n")
            return 1
    sys.stdout.write(f"dev-org deploy: {done}\n")
    return 0


def _refusal(key: pathlib.Path, app_id: str | None) -> str | None:
    """Why a first install cannot start, or None when it can."""
    if not app_id:
        return "no GitHub App id; give --app-id or set GITHUB_APP_ID"
    if not key.is_file():
        return f"no GitHub App key at {key}; give --key"
    return None


def run_deploy(host: RemoteMachine, repo: str, *, source: str, key: pathlib.Path, app_id: str | None) -> int:
    """Set up the hub for ``repo`` on ``host``, or upgrade it in place when it is there."""
    name = hub_name(repo)
    start = ("starting the service", lambda: host.script(service_script(repo, name)))
    if has_hub(host, name):
        upgrade = ("the upgrade", lambda: host.script(upgrade_script(name)))
        return _steps([upgrade, start], f"upgraded the hub for {repo} on {host.host}; config and trace kept")
    why = _refusal(key, app_id)
    if why is not None:
        sys.stdout.write(f"dev-org deploy: {why}\n")
        return 1
    steps = [
        ("the install", lambda: host.script(install_script(name, source, str(app_id)))),
        ("copying the key", lambda: host.copy(key, f"{HUBS_DIR}/{name}/config/{KEY_FILE_NAME}")),
        start,
    ]
    return _steps(steps, f"the hub for {repo} runs on {host.host} as the user service {service_name(name)}")


def deploy(args: argparse.Namespace) -> int:
    """Set up a hub on another machine over SSH, or upgrade the one there.

    ``dev-org deploy <ssh-host> --repo <owner/name>`` clones dev-org on the
    host, writes the hub's config and folders under ``~/dev-org-hub/<name>``,
    copies the GitHub App key, and starts the loop as a user service that
    starts again after the machine restarts. Run again on a host that has
    the hub, it runs ``dev-org upgrade`` there and keeps the config and trace.
    """
    host, repo = getattr(args, "host", None), getattr(args, "repo", None)
    if not host or not repo or "/" not in repo:
        sys.stdout.write(
            "dev-org deploy: give the machine and the project: "
            "dev-org deploy <ssh-host> --repo <owner/name>\n"
        )
        return 1
    # Loaded here, not with the module: the settings take a quarter second to
    # load, and every dev-org command would pay for it (dev-org top's start).
    settings = importlib.import_module("dev_org.service.settings")
    key = pathlib.Path(args.key) if getattr(args, "key", None) else pathlib.Path(settings.PEM_FILE)
    app_id = getattr(args, "app_id", None) or os.environ.get("GITHUB_APP_ID")
    source = getattr(args, "source", None) or DEFAULT_SOURCE
    return run_deploy(remote_machine(host), repo, source=source, key=key, app_id=app_id)
