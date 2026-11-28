"""Command line for dev-org."""

from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys

from dev_org.core.delivery import DeliveryError, DeliveryRunner, make_policy
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.service import GatewayService

#: Every verb this command has. The documentation test requires each one to
#: appear in a worked example, so a verb cannot be added without one.
COMMANDS: tuple[str, ...] = ("check", "deliver", "init")

#: dev-org's own config, where the GitHub App id and the repo live.
CONFIG_DIR = pathlib.Path.home() / ".config" / "dev-org"
KEYS_FILE = CONFIG_DIR / "keys.env"
PEM_FILE = CONFIG_DIR / "dev-org-app.pem"


def _read_key(name: str) -> str | None:
    """One ``NAME=value`` line from dev-org's own keys file."""
    try:
        for line in KEYS_FILE.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def init(args: argparse.Namespace) -> int:
    """Map the repo, CI, board, and resources; establish project links."""
    del args  # the startup contract is issue #4; arguments will be added with it
    print("dev-org init: not implemented yet; issue #4 defines the startup contract")  # noqa: T201
    return 0


def check(args: argparse.Namespace) -> int:
    """Run the repository's fast checks: the same lines CI runs."""
    del args
    gates = ["uv run ruff check . && uv run ruff format --check .", "uv run mypy src"]
    # When this command runs inside pytest (a documented-command test calls
    # it), running pytest again would recurse into the very test that called
    # us. So the pytest gate is added only outside a test run.
    if "PYTEST_CURRENT_TEST" not in os.environ:
        gates.append("uv run pytest -q")
    for gate in gates:
        result = subprocess.run(gate, shell=True, capture_output=True, text=True, check=False)  # noqa: S602
        if result.returncode:
            print("checks failed; run the gates to see the errors")  # noqa: T201
            return 1
    print("All checks passed!")  # noqa: T201
    return 0


def deliver(args: argparse.Namespace) -> int:
    """Run one live delivery: a real issue to a real PR.

    Needs the GitHub App id (``GITHUB_APP_ID`` in
    ``~/.config/dev-org/keys.env``) and the app's private key
    (``~/.config/dev-org/dev-org-app.pem``). The engine is OpenCode over
    ACP, run in a fresh working copy of this repository.
    """
    repo = args.repo
    issue = args.issue
    #: /tmp/opencode is the harness-approved scratch area for this machine.
    workspace = pathlib.Path(args.workspace or "/tmp/opencode/dev-org-delivery")  # noqa: S108
    if args.dry_run:
        print(f"dev-org deliver: would deliver GH-{issue} on {repo} (dry run, no PR)")  # noqa: T201
        return 0
    app_id = _read_key("GITHUB_APP_ID")
    if not app_id:
        print("dev-org deliver: GITHUB_APP_ID is missing from ~/.config/dev-org/keys.env")  # noqa: T201
        return 1
    if not PEM_FILE.exists():
        print("dev-org deliver: dev-org-app.pem is missing from ~/.config/dev-org")  # noqa: T201
        return 1

    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=repo)
    # The delivery policy is the runner's own: a worker may open a PR.
    gateway = GatewayService(board=adapter, git=adapter, policy=make_policy(), ownership=lambda: True)
    runner = DeliveryRunner(workspace=workspace, gateway=gateway)
    try:
        result = runner.deliver(external_id=f"GH-{issue}")
    except DeliveryError as error:
        print(f"dev-org deliver: {error}")  # noqa: T201
        return 1
    print(f"dev-org deliver: {result['external_id']} -> PR #{result['pr']} on {result['branch']}")  # noqa: T201
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch. Returns a process exit code."""
    parser = argparse.ArgumentParser(prog="dev-org", description=__doc__)
    if COMMANDS:
        parser.add_argument("command", nargs="?", choices=COMMANDS)
    parser.add_argument("--repo", default="roykollensvendsen/dev-org", help="the GitHub repository")
    parser.add_argument("--issue", default=None, help="the issue number to deliver")
    parser.add_argument("--workspace", default=None, help="the working copy for the engine")
    parser.add_argument(
        "--dry-run", action="store_true", help="show what would be delivered without opening a PR"
    )
    args = parser.parse_args(argv)
    if args.command == "check":
        return check(args)
    if args.command == "deliver":
        if not args.issue:
            parser.error("deliver needs --issue <number>")
        return deliver(args)
    if args.command == "init":
        return init(args)
    sys.stdout.write("dev-org: nothing to do yet; try 'dev-org check' or 'dev-org init'\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
