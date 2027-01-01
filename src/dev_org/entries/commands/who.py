"""``dev-org who <path or issue>``: whom to ask about a change (issue #1458).

Like Buildroot's ``get-developers``, it names the modules a path, or an
issue's expected files, belong to, with each module's expert, the domain
experts that cover it, the engine it prefers and the person who owns it.
The tables are the ``[maintainers]`` tables of each ``module.toml``, read by
:mod:`dev_org.core.plan.modules.maintainers`.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.core.plan.modules import maintainers
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import ready_check
from dev_org.foundation.support import hub_repo
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.slices.slice_parser import parse_issue

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable
    from pathlib import Path


def _issue_number(target: str) -> str | None:
    """The issue number a target names (``1458``, ``#1458``, ``GH-1458``), or None for a path."""
    text = target.strip().removeprefix("#").removeprefix("GH-")
    return text if text.isdigit() else None


def _read_issue_body(repo: str, number: str) -> str | None:
    """An issue's body from the board, or None when it cannot be read."""
    try:
        issue = ready_check.read_one_issue(repo, number)
    except DeliveryError:
        return None
    return None if issue is None else issue.body


def report(paths: list[str], root: Path) -> dict[str, Any]:
    """Whom to ask about ``paths``: each module they touch and the paths in none."""
    tables = maintainers.read_all(root)
    return {
        "schema": "dev-org.who.v1",
        "paths": paths,
        "modules": [
            {
                "module": table.module,
                "folder": table.folder,
                "module_expert": table.module_expert,
                "domain_experts": list(table.experts),
                "engine": table.engine,
                "owner": table.owner,
            }
            for table in maintainers.modules_for(paths, tables)
        ],
        "unowned": maintainers.unowned(paths, tables),
    }


def lines(found: dict[str, list[Any]]) -> list[str]:
    """The report as a person reads it."""
    modules = found["modules"]
    out = [f"MODULES {len(modules)}"]
    for module in modules:
        out.append(f"{module['module']} ({module['folder']})")
        out.append(f"  module expert: {module['module_expert'] or '(none)'}")
        out.append(f"  domain experts: {', '.join(module['domain_experts']) or '(none)'}")
        out.append(f"  engine: {module['engine'] or '(any)'}")
        out.append(f"  owner: {module['owner'] or '(none)'}")
    out.extend(f"in no module: {path}" for path in found["unowned"])
    return out


def who(
    args: argparse.Namespace,
    *,
    read_body: Callable[[str, str], str | None] = _read_issue_body,
    root: Path | None = None,
) -> int:
    """Name the modules a path or an issue's expected files belong to, and their maintainers."""
    target = str(args.target)
    number = _issue_number(target)
    if number is None:
        paths = [maintainers.normalise(target)]
    else:
        repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
        body = read_body(repo, number)
        if body is None:
            cli_shell.result(f"issue #{number} cannot be read on {repo}")
            return 1
        paths = list(parse_issue(body).expected_files)
    found = report(paths, root or maintainers.default_root())
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(found))
        return 0
    for line in lines(found):
        cli_shell.result(line)
    return 0


__all__ = ["lines", "report", "who"]
