"""Command line for dev-org."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys

from dev_org.agents.acp_adapter import OpenCodeApcAdapter
from dev_org.core.board import BoardIssue, eligible, select
from dev_org.core.delivery import DeliveryError, DeliveryRunner, make_policy
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.service import GatewayService

#: Every verb this command has. The documentation test requires each one to
#: appear in a worked example, so a verb cannot be added without one.
COMMANDS: tuple[str, ...] = ("check", "deliver", "init", "work")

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
    issue = args.issue
    if args.dry_run:
        print(f"dev-org deliver: would deliver GH-{issue} on {args.repo} (dry run, no PR)")  # noqa: T201
        return 0
    return _run_delivery(args, external_id=f"GH-{issue}")


def work(args: argparse.Namespace) -> int:
    """Choose the next clear issue from the board and deliver it.

    The loop's selection step: read the open issues, pick the
    highest-priority eligible one (a delivery, no blockers, no open PR,
    no human decision needed), and run one delivery on it. A guard limits
    it to one delivery per run, and it refuses when no issue is clear.
    """
    if args.dry_run:
        # The documented dry run must work without a board read (e.g. in
        # CI, where there is no authenticated gh token): it shows the shape
        # of the choice and stops.
        print("dev-org work: would pick the next clear eligible issue from the board.")  # noqa: T201
        print("dev-org work: dry run, no PR opened.")  # noqa: T201
        return 0
    issues = _fetch_open_issues(args.repo)
    chosen = select(issues)
    if chosen is None:
        reasons = [f"#{i.external_id}: {eligible(i)}" for i in issues]
        print("dev-org work: no clear eligible issue to deliver right now.")  # noqa: T201
        for reason in reasons:
            print(f"  {reason}")  # noqa: T201
        return 1
    print(f"dev-org work: picked #{chosen.external_id} — {chosen.title}")  # noqa: T201
    return _run_delivery(args, external_id=f"GH-{chosen.external_id}")


def _gh() -> str:
    """The gh executable's absolute path (S607: no partial path)."""
    found = shutil.which("gh")
    if not found:
        message = "gh is not installed"
        raise DeliveryError(message)
    return found


def _fetch_open_issues(repo: str) -> list[BoardIssue]:
    """Open issues as the selector sees them, from the authenticated board.

    A PR for the same branch counts as already in flight, so the loop does
    not start a second delivery for it.
    """
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "issue", "list", "-R", repo, "--state", "open", "--json", "number,title,labels"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        message = f"dev-org work: cannot read the board: {probe.stderr.strip()[-200:]}"
        raise DeliveryError(message)
    issues = json.loads(probe.stdout)
    result: list[BoardIssue] = []
    for issue in issues:
        number = str(issue["number"])
        prs = subprocess.run(  # noqa: S603 - gh with our own arguments
            [gh, "pr", "list", "-R", repo, "--state", "open", "--head", f"devorg-t-GH-{number}-fix"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        labels = frozenset(str(label["name"]) for label in (issue.get("labels") or []))
        result.append(
            BoardIssue(
                external_id=number,
                title=str(issue["title"]),
                labels=labels,
                has_open_pr=bool(prs.stdout.strip()),
            )
        )
    return result


def _run_delivery(args: argparse.Namespace, *, external_id: str) -> int:
    """Shared delivery setup and run; the exit code."""
    #: /tmp/opencode is the harness-approved scratch area for this machine.
    workspace = pathlib.Path(args.workspace or "/tmp/opencode/dev-org-delivery")  # noqa: S108
    app_id = _read_key("GITHUB_APP_ID")
    if not app_id:
        print("dev-org deliver: GITHUB_APP_ID is missing from ~/.config/dev-org/keys.env")  # noqa: T201
        return 1
    if not PEM_FILE.exists():
        print("dev-org deliver: dev-org-app.pem is missing from ~/.config/dev-org")  # noqa: T201
        return 1

    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=args.repo)
    gateway = GatewayService(board=adapter, git=adapter, policy=make_policy(), ownership=lambda: True)
    # Choosing the engine is the caller's job (adapter selection), never the
    # core's: the runner only knows the EngineAdapter contract.
    engine = OpenCodeApcAdapter()
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine)
    try:
        result = runner.deliver(external_id=external_id)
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
    if args.command == "work":
        return work(args)
    if args.command == "init":
        return init(args)
    sys.stdout.write("dev-org: nothing to do yet; try 'dev-org check', 'dev-org work', or 'dev-org init'\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
