"""The ``init`` command: map a repository, or set one project hub up.

Two forms share one command. ``dev-org init --hub DIR`` sets a hub's own
folders and settings in ``DIR`` (the t-GH-911 slice). Plain ``dev-org init``
maps the repository it runs in (the start-up look of section 4): it names each
piece a project needs as found or missing, says how to add a missing one, and
exits 0 only when nothing is missing. The look writes nothing and changes
nothing, so running it twice gives the same answer and leaves the ``--hub``
form as it was. ``dev-org init --write`` first writes a missing issue form and
CI workflow from dev-org's templates, the workflow running the check commands
the settings name, keeps every file already there, and then prints the same map.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

from dev_org.core.plan.repository import repository_fill, repository_readiness
from dev_org.entries.cli import cli_shell
from dev_org.foundation.support.hub_init import hub_init
from dev_org.service import settings

if TYPE_CHECKING:
    import argparse


def init(args: argparse.Namespace) -> int:
    """Map the repository, or set one project hub up in a folder.

    With ``--hub DIR`` the command gives the hub its own two dev-org folders
    and its project settings inside ``DIR`` and prints the two environment
    settings that point a dev-org at it (DEL-R60). Without ``--hub`` it looks
    over the repository it runs in and names each of the pieces a project
    needs (a licence, a specification, a CI workflow, an issue form and the
    project's check commands) as found or missing, with one plain sentence on
    how to add each missing one. The look exits 0 when nothing is missing and
    1 otherwise, and writes nothing (CLI-R32).
    """
    hub = getattr(args, "hub", None)
    if hub:
        return hub_init(
            hub,
            project=getattr(args, "project", "") or "",
            engine=getattr(args, "engine", "") or "opencode",
            model=getattr(args, "model", "") or "",
        )
    repo = pathlib.Path.cwd()
    report = repository_readiness.assess(repo, check_commands=_check_commands())
    if getattr(args, "write", False):
        _print_filled(repository_fill.fill(repo, report, check_commands=_check_commands()))
        report = repository_readiness.assess(repo, check_commands=_check_commands())
    _print_report(report)
    return 0 if not repository_readiness.missing(report) else 1


def _print_filled(filled: list[repository_fill.Filled]) -> None:
    """One line per fillable piece: the path written, or ``kept`` when it was there."""
    for item in filled:
        verdict = f"wrote {item.path}" if item.written else "kept"
        cli_shell.result(f"{item.name}: {verdict}")


def _check_commands() -> tuple[str, ...]:
    """The project's configured check commands, as the settings name them.

    The look reports check commands as found when the settings hold them: the
    ``[project]`` table's single ``checks`` or ``check_command``, or the
    ``[checks."owner/repo"]`` list for the project's repository.
    """
    project = settings.project_settings()
    named = settings.project_check_commands(str(project.get("repository") or ""))
    single = project.get("checks") or project.get("check_command")
    if isinstance(single, str) and single.strip():
        return (single.strip(), *named)
    return named


def _print_report(report: list[repository_readiness.Readiness]) -> None:
    """One line per mapped piece: found, or missing with its next step."""
    for item in report:
        if item.found:
            cli_shell.result(f"{item.name}: found")
        else:
            cli_shell.result(f"{item.name}: missing — {item.next_step}")


__all__ = ["init"]
