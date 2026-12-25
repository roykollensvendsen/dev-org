"""The ``epics-file`` command: file a new project's epics once, after a yes (GH-4339).

The project-start skill writes a project's epics and the owner approves them.
Filing them by hand with GitHub's own tool can double them when a session stops
halfway and starts again, and it skips the board contract. This command reads
the epics from one Markdown file, prints what it would file, files each through
the board contract only on ``--yes``, and can run again without making doubles:
an epic whose title is already open on the board is skipped and named. Without
``--yes`` it changes nothing; ``--json`` prints one document with what it filed
and what it skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from dev_org import board_wiring, cli_shell

if TYPE_CHECKING:
    import argparse

#: The label an epic carries on the board (BOARD-R32).
EPIC_LABEL = "type:epic"

#: One section of the file starts with an epic heading; the title is its line.
_SECTION = re.compile(r"(?m)^## Epic: ")


class EpicBoard(Protocol):
    """The board surface the command files through (section 4).

    It reads the open issues to find already-open epics, and creates one.
    The GitHub and local file boards both fit it.
    """

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues in the common work model."""

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and milestone; return its number."""


@dataclass(frozen=True)
class Epic:
    """One epic read from the file: its title and the text under its heading."""

    title: str
    body: str


def epics_file(args: argparse.Namespace) -> int:
    """Read the epics from one Markdown file and, on a yes, file them once (GH-4339).

    ``FILE`` names the Markdown file with one ``## Epic:`` heading per epic.
    Without ``--yes`` it only prints what it would file; with ``--yes`` it files
    each epic through the board contract and skips the ones already open.
    """
    path = str(getattr(args, "file", "") or "")
    confirm = bool(getattr(args, "yes", False))
    as_json = bool(getattr(args, "json", False))
    repo = str(getattr(args, "repo", "") or "")
    return _run(path, repo, confirm=confirm, as_json=as_json)


def _run(path: str, repo: str, *, confirm: bool, as_json: bool) -> int:
    """Read, plan, and optionally file the epics; print the report."""
    if not path:
        raise cli_shell.usage(
            "epics-file needs the file that holds the epics",
            why="the Markdown file to read is not named",
            next_step="dev-org epics-file epics.md --repo local:<dir>",
        )
    try:
        epics = read_epics(Path(path))
    except OSError as error:
        raise cli_shell.failed(
            f"the epics file cannot be read: {path}",
            why=str(error),
            next_step="point epics-file at a readable Markdown file",
        ) from error
    board = _board(repo)
    plan = _plan(epics, _open_titles(board))
    filed = _file_epics(board, plan.to_file) if confirm else tuple(epic.title for epic in plan.to_file)
    skipped = tuple(epic.title for epic in plan.skipped)
    if as_json:
        cli_shell.json_result(_json_report(filed, skipped))
        return 0
    _print_report("filed" if confirm else "would file", filed, skipped)
    return 0


def read_epics(path: Path) -> tuple[Epic, ...]:
    """The epics in one file, one per ``## Epic:`` heading, in file order."""
    text = path.read_text(encoding="utf-8")
    starts = [match.start() for match in _SECTION.finditer(text)]
    if not starts:
        return ()
    parts = [text[start:stop] for start, stop in zip(starts, [*starts[1:], None], strict=True)]
    return tuple(_parse_section(part) for part in parts)


def _parse_section(section: str) -> Epic:
    """One epic from a section: its title line and the body under it."""
    head, _, body = section.partition("\n")
    return Epic(title=head.removeprefix("## Epic: ").strip(), body=body.strip())


@dataclass(frozen=True)
class _Plan:
    """The split of the file's epics into ones to file and ones to skip."""

    to_file: tuple[Epic, ...]
    skipped: tuple[Epic, ...]


def _plan(epics: tuple[Epic, ...], open_titles: set[str]) -> _Plan:
    """An epic already open on the board is skipped; the rest are to file."""
    to_file = tuple(epic for epic in epics if epic.title not in open_titles)
    skipped = tuple(epic for epic in epics if epic.title in open_titles)
    return _Plan(to_file, skipped)


def _open_titles(board: EpicBoard) -> set[str]:
    """The titles of the open epics already on the board."""
    titles: set[str] = set()
    for issue in board.fetch_changes():
        labels = issue.get("labels")
        if isinstance(labels, list) and EPIC_LABEL in labels:
            titles.add(str(issue.get("title") or ""))
    return titles


def _file_epics(board: EpicBoard, epics: tuple[Epic, ...]) -> tuple[str, ...]:
    """File each epic through the board contract; return the titles it filed."""
    for epic in epics:
        board.create_issue(title=epic.title, body=epic.body, labels=(EPIC_LABEL,), milestone=None)
    return tuple(epic.title for epic in epics)


def _json_report(filed: tuple[str, ...], skipped: tuple[str, ...]) -> dict[str, object]:
    """One document naming the epics filed and the ones skipped."""
    return {"filed": list(filed), "skipped": list(skipped)}


def _print_report(kind: str, filed: tuple[str, ...], skipped: tuple[str, ...]) -> None:
    """Print what was filed or would be, then the open epics skipped."""
    cli_shell.result(f"dev-org epics-file: {kind} {len(filed)} {_heading(len(filed))}:")
    for title in filed:
        cli_shell.result(f"  {title}")
    if skipped:
        cli_shell.result(f"dev-org epics-file: {len(skipped)} already open, skipped:")
        for title in skipped:
            cli_shell.result(f"  {title}")


def _heading(count: int) -> str:
    """``epic`` for one, ``epics`` otherwise."""
    return "epic" if count == 1 else "epics"


def _board(repo: str) -> EpicBoard:
    """The board the command files on, or a clear error when none can be reached."""
    board = board_wiring.show_board(repo)
    if board is None:
        raise cli_shell.unreachable(
            "the board cannot be reached",
            why="no board credentials are set up, and no local board was named",
            next_step="install gh and authenticate, or read the board with --repo local:<dir>",
        )
    return board


__all__ = ["epics_file"]
