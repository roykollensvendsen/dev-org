"""The ``project`` command: check a new project against its board (issues #4373, #4648, epic #4310).

``dev-org project requirements --spec <path>`` reads the requirement ids of a
project's specification, such as ``ABC-R1``, and the open epics on the
board, and lists each requirement no epic names. The board comes from the
board wiring and the epics are read through the board contract alone
(ADR-DEV-012), so this command imports no adapter. It writes nothing.

``dev-org project overview --spec <path>`` prints the one page the
start-project skill promises: every requirement with the epics that name it,
the number of epics, and the epics in an order where each comes after those
it waits for. A circle in what the epics wait for is named instead of
ordered. ``--json`` prints the same facts as one document. It reads the board
only and changes nothing.
"""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING

from dev_org import board_wiring, cli_shell, hub_repo
from dev_org.core import project_overview
from dev_org.core.requirement_epics import uncovered_requirements

if TYPE_CHECKING:
    import argparse

    from dev_org.core.adapter_contracts.board import BoardAdapter


def project(args: argparse.Namespace) -> int:
    """Check a project's requirements against its epics, or print its overview page."""
    verb = getattr(args, "verb", "requirements")
    if verb == "overview":
        return _overview(args)
    return _requirements(args)


def _requirements(args: argparse.Namespace) -> int:
    """Check that every requirement of the specification belongs to an epic.

    ``dev-org project requirements --spec <path>`` exits 0 when every
    requirement id is named by an open epic, and 1 with the uncovered ids,
    one per line, when some are not. It exits 2 without a readable
    specification and 3 when the board cannot be read.
    """
    spec_text = _spec_text(getattr(args, "spec", None))
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    try:
        missing = uncovered_requirements(spec_text, _board(repo))
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error)[:200], next_step="dev-org doctor"
        ) from None
    if not missing:
        cli_shell.result("every requirement belongs to an epic")
        return int(cli_shell.Exit.OK)
    for requirement in missing:
        cli_shell.result(requirement)
    raise cli_shell.failed(
        f"{len(missing)} requirement(s) belong to no epic",
        why="each requirement of the specification is named in the body of an open type:epic issue",
        next_step="name each listed id in the epic that delivers it",
    )


def _overview(args: argparse.Namespace) -> int:
    """Print the project's overview page: requirements, epics, and their order.

    ``dev-org project overview --spec <path>`` exits 0 when every requirement
    belongs to an epic and the epics hold no circle, and 1 otherwise, with the
    page printed either way. It exits 2 without a readable specification and 3
    when the board cannot be read. It writes nothing on the board.
    """
    spec_text = _spec_text(getattr(args, "spec", None))
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    try:
        overview = project_overview.build_overview(spec_text, _board(repo))
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error)[:200], next_step="dev-org doctor"
        ) from None
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(project_overview.document(overview), ensure_ascii=False, default=str))
    else:
        for line in project_overview.lines(overview):
            cli_shell.result(line)
    if overview.circle is not None or overview.uncovered:
        return int(cli_shell.Exit.FAILED)
    return int(cli_shell.Exit.OK)


def _spec_text(spec: str | None) -> str:
    """The specification's text, or a usage error that says how to give one."""
    if not spec:
        raise cli_shell.usage(
            "say which specification: dev-org project --spec <path>",
            next_step="dev-org project --help",
        )
    try:
        return pathlib.Path(spec).read_text(encoding="utf-8")
    except OSError as error:
        raise cli_shell.usage(f"the specification cannot be read: {spec}", why=str(error)[:200]) from None


def _board(repo: str) -> BoardAdapter:
    """The board of ``repo`` the board wiring chose: GitHub as the App, or a ``local:`` file board."""
    board = board_wiring.show_board(repo)
    if board is None:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)
    return board
