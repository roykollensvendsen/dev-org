"""The ``who`` command: name the maintainers of a path or an issue (issue #1458).

Buildroot's ``get-developers`` reads a patch and says whom to ask. ``dev-org
who <path>`` names the module a path belongs to, and ``dev-org who <issue>``
the modules its expected files touch, each with its module expert, domain
experts, preferred engine and owner, read from the modules' ``module.toml``.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.cli_shell import no_such_issue, unreachable, usage
from dev_org.core import maintainers
from dev_org.core.board import expected_files
from dev_org.core.delivery import DeliveryError

if TYPE_CHECKING:
    import argparse

_REPO_DEFAULT = "roykollensvendsen/dev-org"

#: An issue as a person types it: ``1458``, ``#1458`` or ``GH-1458``.
_ISSUE = re.compile(r"^(?:#|GH-)?(\d+)$", re.IGNORECASE)


def who(args: argparse.Namespace) -> int:
    """Print the modules and maintainers of one path or one issue's expected files."""
    target = str(getattr(args, "target", "") or "")
    if not target:
        raise usage("who needs a path or an issue", why="nothing to look up", next_step="dev-org who 17")
    root = Path(str(getattr(args, "root", "") or Path.cwd()))
    match = _ISSUE.match(target)
    paths = _issue_paths(match.group(1), str(getattr(args, "repo", _REPO_DEFAULT))) if match else [target]
    found = maintainers.modules_for(paths, maintainers.load_modules(root))
    if bool(getattr(args, "json", False)):
        cli_shell.json_result({"target": target, "modules": [_as_dict(module) for module in found]})
        return 0
    sys.stdout.write("".join(f"{line}\n" for line in report_lines(target, found)))
    return 0


def _issue_paths(number: str, repo: str) -> list[str]:
    try:
        issues = service._fetch_open_issues(repo)
    except DeliveryError as error:
        raise unreachable("the board cannot be read", why=str(error), next_step="gh auth status") from error
    issue = next((item for item in issues if item.external_id in {number, f"GH-{number}"}), None)
    if issue is None:
        raise no_such_issue(f"#{number} does not exist", why="no open issue", next_step="dev-org status")
    return sorted(expected_files(issue.body))


def _as_dict(module: maintainers.Module) -> dict[str, object]:
    return {
        "name": module.name,
        "folder": module.folder,
        "expert": module.expert,
        "experts": list(module.experts),
        "engine": module.engine,
        "owner": module.owner,
    }


def report_lines(target: str, found: list[maintainers.Module]) -> list[str]:
    """The lines ``who`` prints: one block per module, or a line saying there is none."""
    if not found:
        return [f"{target}: in no module that names its maintainers"]
    lines: list[str] = []
    for module in found:
        lines.append(f"{module.name} ({module.folder})")
        lines.append(f"  module expert: {module.expert}")
        lines.append(f"  domain experts: {', '.join(module.experts) or 'none'}")
        lines.append(f"  engine: {module.engine or 'any'}")
        lines.append(f"  owner: {module.owner or 'nobody named'}")
    return lines
