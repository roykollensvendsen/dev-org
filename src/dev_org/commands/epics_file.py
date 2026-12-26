"""The ``epics-file`` command: file a new project's epics once, after a yes (issue #4339, epic #4310).

``dev-org epics-file FILE`` reads one Markdown file with a ``## Epic: <title>``
heading per epic, its outcome and its "Done when" below the heading. With no
``--yes`` it only prints what it would file. With ``--yes`` it files each epic
through the board contract with the ``type:epic`` label, and skips an epic
whose title is already open on the board, so a second run files nothing new.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import TYPE_CHECKING, Protocol

from dev_org import board_wiring, cli_shell, hub_repo
from dev_org.core import requirement_refs
from dev_org.core.requirement_epics import EPIC_LABEL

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
    """Show, or with ``--yes`` file, the epics of one Markdown file."""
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
