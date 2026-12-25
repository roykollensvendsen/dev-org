"""The ``epics-file`` command: file a project's epics from one Markdown file (epic #4310).

The project-start skill (issue #4311, part of epic #4310) writes a project's
epics for the owner to approve. Filing them by hand with GitHub's own tool can
make doubles when a session stops halfway and starts again, and it skips the
board contract. ``epics-file`` is that board step: it reads the epics from one
Markdown file, prints what it would file, files only on a ``--yes``, and runs
again without making doubles, because an epic whose title is already open on
the board is skipped and named (BOARD-R32: an epic's title names its outcome).

``dev-org epics-file FILE`` reads one ``## Epic:`` heading per epic, with its
``### Outcome`` sentence and ``### Done when`` bullets. Without ``--yes`` it
only prints what it would file and changes nothing; with ``--yes`` it files
each new epic through the board contract with the ``type:epic`` label and
nothing else. ``--json`` prints one document naming the epics it filed and the
ones it skipped. Reading the open epics goes through the ``BoardAdapter``
contract, and creating through the ``create_issue`` surface both the GitHub and
the local file adapters offer (ADR-DEV-012: the command never names an
adapter; the wiring chooses it).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org import board_wiring, cli_shell, hub_repo
from dev_org.cli_shell import failed, unreachable, usage

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable


@runtime_checkable
class EpicsBoard(Protocol):
    """The board surface ``epics-file`` needs: the open issues and a create.

    ``fetch_changes`` is the ``BoardAdapter`` contract (how the command reads
    the open epics); ``create_issue`` is the surface both the GitHub and the
    local file adapters offer for writing an issue (ADR-DEV-012: the command
    knows the contract, never an adapter).
    """

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues as the common work model (title, body)."""
        ...

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and milestone; return its number."""
        ...


#: The label every epic carries, and nothing else (BOARD-R32).
TYPE_EPIC_LABEL = "type:epic"

#: The heading that opens one epic in the file.
_EPIC_HEADING = "## Epic:"
#: The heading of an epic's outcome sentence, one level below its heading.
_OUTCOME_HEADING = "### Outcome"
#: The heading of an epic's "done when" bullets, one level below its heading.
_DONE_HEADING = "### Done when"

#: The GitHub repository the board commands read, the hub's own by default
#: (DEL-R60): a hub serves the project its settings name, so the command never
#: names dev-org's own repository itself.
_REPO_DEFAULT = hub_repo.hub_repository

#: Builds the board for a repository; the wiring builds the real one, and
#: tests put a stand-in here.
BOARD_FACTORY: Callable[[str], EpicsBoard | None] = board_wiring.show_board


@dataclass(frozen=True)
class Epic:
    """One epic read from the file: its title, its outcome and its "done when"."""

    title: str
    outcome: str
    done_when: tuple[str, ...]


def epics_file(args: argparse.Namespace) -> int:
    """File the epics one Markdown file holds, after showing what it would file.

    Reads the file's ``## Epic:`` sections, prints the plan, and without
    ``--yes`` changes nothing. With ``--yes`` it files each epic whose title is
    not already open on the board, skipping and naming the rest, so a second
    run files nothing new.
    """
    file = str(getattr(args, "file", "") or "")
    repo = str(getattr(args, "repo", _REPO_DEFAULT))
    confirm = bool(getattr(args, "yes", False))
    as_json = bool(getattr(args, "json", False))
    if not file:
        raise usage(
            "epics-file needs the markdown file that holds the epics",
            why="the file to read is not named",
            next_step="dev-org epics-file <file> --repo local:<dir>",
        )
    epics = _read_epics(file)
    board = BOARD_FACTORY(repo)
    if board is None:
        raise unreachable(
            "the board cannot be written",
            why="no board adapter is set up for this repository",
            next_step="install gh and authenticate, or file against the board with --repo local:<dir>",
        )
    return _run(board, epics, file, confirm=confirm, as_json=as_json)


def _run(
    board: EpicsBoard,
    epics: list[Epic],
    file: str,
    *,
    confirm: bool,
    as_json: bool,
) -> int:
    """File the epics on one board, or print the plan, and report it."""
    try:
        open_titles = {str(row.get("title") or "") for row in board.fetch_changes()}
    except RuntimeError as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step="install gh and authenticate, or read the board with --repo local:<dir>",
        ) from error
    to_file, skipped = _plan(epics, open_titles)
    if not confirm:
        _report_dry_run(file, epics, to_file, skipped, as_json=as_json)
        return 0
    filed = _file_epics(board, to_file)
    _report_filed(file, filed, skipped, as_json=as_json)
    return 0


def parse_epics(text: str) -> list[Epic]:
    """Every ``## Epic:`` section in the text, in order, with its own words.

    A section runs from its ``## Epic:`` heading to the next one. Each epic's
    title is the heading's rest; its ``### Outcome`` paragraph and ``### Done
    when`` bullets follow one level down. A section with no title is left out.
    """
    epics: list[Epic] = []
    sections = _epic_sections(text)
    for title, lines in sections:
        if not title:
            continue
        epics.append(_one_epic(title, lines))
    return epics


def render_epic_body(epic: Epic) -> str:
    """One epic's body in the shape BOARD-E3 holds: outcome, then done-when.

    The body carries ``## Outcome``, one sentence, and ``## Done when``, plain
    bullets that say how — exactly what an epic is (BOARD-R32).
    """
    lines = ["## Outcome", "", epic.outcome, "", "## Done when", ""]
    lines.extend(f"- {item}" for item in epic.done_when)
    return "\n".join(lines) + "\n"


def _plan(epics: list[Epic], open_titles: set[str]) -> tuple[list[Epic], list[Epic]]:
    """Split the epics into those to file and those already open by title.

    An epic whose title is already an open issue's title is skipped; its title
    names its outcome, so a same-named open epic is the same outcome (BOARD-R32).
    """
    to_file = [epic for epic in epics if epic.title not in open_titles]
    skipped = [epic for epic in epics if epic.title in open_titles]
    return to_file, skipped


def _read_epics(file: str) -> list[Epic]:
    """Parse the file's epics, or fail naming the fault (exit 1)."""
    try:
        text = Path(file).read_text(encoding="utf-8")
    except OSError as error:
        raise failed(
            f"the epics file cannot be read: {file}",
            why=str(error),
            next_step="point the command at a readable markdown file",
        ) from error
    return parse_epics(text)


def _epic_sections(text: str) -> list[tuple[str, list[str]]]:
    """The ``## Epic:`` sections of the text, as ``(title, lines)`` pairs."""
    sections: list[tuple[str, list[str]]] = []
    title: str | None = None
    lines: list[str] = []
    for raw in text.splitlines():
        if raw.startswith(_EPIC_HEADING):
            if title is not None:
                sections.append((title, lines))
            title = raw[len(_EPIC_HEADING) :].strip()
            lines = []
        elif title is not None:
            lines.append(raw)
    if title is not None:
        sections.append((title, lines))
    return sections


def _one_epic(title: str, lines: list[str]) -> Epic:
    """One epic's outcome and done-when bullets from its section's lines."""
    outcome_parts: list[str] = []
    done_when: list[str] = []
    section: str | None = None
    for raw in lines:
        stripped = raw.strip()
        if stripped == _OUTCOME_HEADING:
            section = "outcome"
            continue
        if stripped == _DONE_HEADING:
            section = "done"
            continue
        if section == "outcome":
            if stripped:
                outcome_parts.append(stripped)
        elif section == "done" and stripped.startswith("-"):
            done_when.append(stripped.lstrip("- ").strip())
    return Epic(title=title, outcome=" ".join(outcome_parts), done_when=tuple(done_when))


def _file_epics(board: EpicsBoard, epics: list[Epic]) -> list[tuple[str, Epic]]:
    """Create each epic on the board, returning ``(number, epic)`` in order."""
    filed: list[tuple[str, Epic]] = []
    for epic in epics:
        number = board.create_issue(
            title=epic.title,
            body=render_epic_body(epic),
            labels=(TYPE_EPIC_LABEL,),
            milestone=None,
        )
        filed.append((str(number), epic))
    return filed


def _report_dry_run(
    file: str,
    epics: list[Epic],
    to_file: list[Epic],
    skipped: list[Epic],
    *,
    as_json: bool,
) -> None:
    """Print the plan only; nothing has been written."""
    if as_json:
        cli_shell.json_result(
            {
                "schema": "dev-org.epics-file.v1",
                "file": file,
                "dry_run": True,
                "filed": [{"title": epic.title} for epic in to_file],
                "skipped": [{"title": epic.title} for epic in skipped],
            }
        )
        return
    cli_shell.result(f"dev-org epics-file: {file} holds {len(epics)} epic" + _s(len(epics)))
    cli_shell.result(f"dev-org epics-file: would file {len(to_file)}:")
    for epic in to_file:
        cli_shell.result(f"  {epic.title}")
    cli_shell.result(f"dev-org epics-file: would skip {len(skipped)} (already open):")
    for epic in skipped:
        cli_shell.result(f"  {epic.title}")
    cli_shell.result("dev-org epics-file: nothing was filed (run again with --yes to file them)")


def _report_filed(
    file: str,
    filed: list[tuple[str, Epic]],
    skipped: list[Epic],
    *,
    as_json: bool,
) -> None:
    """Print what was filed and what was skipped."""
    if as_json:
        cli_shell.json_result(
            {
                "schema": "dev-org.epics-file.v1",
                "file": file,
                "dry_run": False,
                "filed": [{"number": number, "title": epic.title} for number, epic in filed],
                "skipped": [{"title": epic.title} for epic in skipped],
            }
        )
        return
    cli_shell.result(f"dev-org epics-file: filed {len(filed)}:")
    for number, epic in filed:
        cli_shell.result(f"  #{number} {epic.title}")
    cli_shell.result(f"dev-org epics-file: skipped {len(skipped)} (already open):")
    for epic in skipped:
        cli_shell.result(f"  {epic.title}")


def _s(count: int) -> str:
    """The plural suffix for ``count`` items."""
    return "" if count == 1 else "s"


__all__ = [
    "BOARD_FACTORY",
    "TYPE_EPIC_LABEL",
    "Epic",
    "EpicsBoard",
    "epics_file",
    "parse_epics",
    "render_epic_body",
]
