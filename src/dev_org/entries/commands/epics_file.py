"""The ``epics-file`` command: file a new project's epics once, after a yes (issue #4339, epic #4310).

``dev-org epics-file FILE`` reads one Markdown file with a ``## Epic: <title>``
heading per epic, its outcome and its "Done when" below the heading. With no
``--yes`` it only prints what it would file. With ``--yes`` it files each epic
through the board contract with the ``type:epic`` label, and skips an epic
whose title is already open on the board, so a second run files nothing new.

``dev-org epics-file --dry-run FILE`` is the first look over a file of epic
drafts (issue #4525, step 4 of the project start): it prints each draft's
title, the requirement ids it covers and the drafts it waits for by name, in
an order where each comes after the drafts it waits for. A draft that waits
for a name no draft has, or a circle of waits, is refused with the names
involved, and the board is never touched.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
from typing import TYPE_CHECKING, Protocol

from dev_org.core.plan.spec import epic_drafts, requirement_refs
from dev_org.core.plan.spec.requirement_epics import EPIC_LABEL
from dev_org.entries.cli import cli_shell
from dev_org.foundation.support import hub_repo
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import argparse

_HEADING = re.compile(r"^## Epic:\s*(.+?)\s*$", re.MULTILINE)


class _FilingBoard(Protocol):
    """The part of a board this command needs: its open issues, and filing a new one."""

    def fetch_changes(self) -> list[dict[str, object]]: ...

    def create_issue(
        self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None
    ) -> str: ...


def read_epics(text: str) -> list[dict[str, str]]:
    """Each epic of the file as its ``title`` and ``body``, in file order."""
    heads = list(_HEADING.finditer(text))
    ends = [head.start() for head in heads[1:]] + [len(text)]
    return [
        {"title": head.group(1), "body": text[head.end() : end].strip()}
        for head, end in zip(heads, ends, strict=True)
    ]


def _skip_reason(epic: dict[str, str], open_titles: set[str], spec_text: str | None) -> str | None:
    """Why the epic is not filed: already open, or a requirement the specification lacks."""
    if epic["title"] in open_titles:
        return "already open"
    return None if spec_text is None else requirement_refs.refusal(epic["body"], spec_text)


def file_epics(
    epics: list[dict[str, str]], board: _FilingBoard, *, yes: bool, spec_text: str | None = None
) -> dict[str, list[dict[str, str]]]:
    """File the epics not yet open on the board when ``yes``; name the ones skipped.

    With ``spec_text``, an epic whose ``## Requirement`` section is missing or
    names an id the specification lacks is refused, and the reason names it.
    """
    open_titles = {str(issue.get("title") or "") for issue in board.fetch_changes()}
    filed: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    for epic in epics:
        reason = _skip_reason(epic, open_titles, spec_text)
        if reason:
            skipped.append({"title": epic["title"], "reason": reason})
            continue
        number = (
            board.create_issue(title=epic["title"], body=epic["body"], labels=(EPIC_LABEL,), milestone=None)
            if yes
            else ""
        )
        filed.append({"title": epic["title"], "number": number})
        open_titles.add(epic["title"])
    return {"filed": filed, "skipped": skipped}


def epics_file(args: argparse.Namespace) -> int:
    """Show, or with ``--yes`` file, the epics of one Markdown file; ``--dry-run`` shows the first look."""
    if getattr(args, "dry_run", False):
        return _first_look(getattr(args, "file", None))
    epics = read_epics(_text(getattr(args, "file", None)))
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    yes = bool(getattr(args, "yes", False))
    spec = getattr(args, "spec", None)
    spec_text = _text(spec) if spec else None
    outcome = file_epics(epics, _board(repo), yes=yes, spec_text=spec_text)
    if getattr(args, "json", False):
        cli_shell.result(
            json.dumps({"schema": "dev-org.epics-file.v1", "dry_run": not yes, **outcome}, indent=2)
        )
        return int(cli_shell.Exit.OK)
    verb = "filed" if yes else "would file"
    for epic in outcome["filed"]:
        cli_shell.result(
            f"{verb}: {epic['title']} {('#' + epic['number']) if epic['number'] else ''}".rstrip()
        )
    for epic in outcome["skipped"]:
        cli_shell.result(f"skipped, {epic['reason']}: {epic['title']}")
    if not yes:
        cli_shell.result("nothing filed; run again with --yes to file")
    return int(cli_shell.Exit.OK)


def _first_look(path: str | None) -> int:
    """Print the drafts of one file in waiting order, or refuse them by name (exit 1)."""
    drafts = epic_drafts.read_drafts(_draft_text(path))
    try:
        ordered = epic_drafts.waiting_order(drafts)
    except epic_drafts.EpicDraftsError as error:
        raise cli_shell.failed(str(error)) from error
    _print_first_look(ordered)
    return int(cli_shell.Exit.OK)


def _draft_text(path: str | None) -> str:
    """The text one draft file holds, or an error naming the fault."""
    if not path:
        raise cli_shell.usage(
            "no file of epic drafts given",
            why="--dry-run reads the drafts from a FILE",
            next_step="dev-org epics-file --dry-run FILE",
        )
    try:
        return pathlib.Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise cli_shell.failed(
            f"the draft file cannot be read: {path}",
            why=str(error),
            next_step="point the command at a readable markdown file of epic drafts",
        ) from error


def _print_first_look(ordered: tuple[epic_drafts.EpicDraft, ...]) -> None:
    """Print each draft in waiting order: its title, its requirements, its waits."""
    cli_shell.result("The first look — nothing is filed yet:")
    for number, draft in enumerate(ordered, start=1):
        covers = ", ".join(draft.requirements) if draft.requirements else "nothing"
        waits = ", ".join(draft.waits_for) if draft.waits_for else "nothing"
        cli_shell.result(f"  {number}. {draft.title}")
        cli_shell.result(f"     covers {covers}")
        cli_shell.result(f"     waits for {waits}")
    cli_shell.result("Nothing is filed; run without --dry-run to file the epics.")
    sys.stdout.flush()


def _text(path: str | None) -> str:
    """The epics file's text, or a usage error that says how to give one."""
    if not path:
        raise cli_shell.usage(
            "say which file: dev-org epics-file FILE", next_step="dev-org epics-file --help"
        )
    try:
        return pathlib.Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise cli_shell.usage(f"the epics file cannot be read: {path}", why=str(error)[:200]) from None


def _board(repo: str) -> _FilingBoard:
    """The board of ``repo`` the board wiring chose, or an unreachable error."""
    board = board_wiring.show_board(repo)
    if board is None:
        raise cli_shell.unreachable(
            "the board cannot be reached",
            why="the GitHub App id or key is missing",
            next_step="dev-org doctor",
        )
    return board
