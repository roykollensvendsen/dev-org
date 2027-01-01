"""The seamed attempts' stored records and branch names (slice S9, issue #2011).

A seamed attempt runs as separate steps, each one picking up where the last
stopped. Between steps its state lives in the state folder: ``attempts.json``
holds the attempts in flight (loaded and saved by :mod:`dev_org.service.delivery.attempt_records`),
``created.jsonl`` proves what dev-org created (DEL-R36, kept by
:mod:`dev_org.foundation.state.created_things`), and the delivery branch of each issue is
named the GIT-R1 way. These are the GEN-R44 seams: one
look with the board folder, the scripted engine, the GitHub folder and the
clock (CLI-R39, BOARD-R27).
"""

from __future__ import annotations

import contextlib
import re
import shutil
import subprocess
from datetime import UTC
from typing import TYPE_CHECKING, Protocol

from dev_org.model.board.board import UNREADABLE, BoardIssue, dependency_states
from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    import pathlib
    from datetime import datetime

    from dev_org.core.observe.log.log import FileLogStore, LogRecord
    from dev_org.model.contracts.adapter_contracts.board import BoardAdapter


class _PrFinder(Protocol):
    """The one pull request read a look needs: the open PR of a branch.

    The GitHub folder of a look offers only this part of the gateway's
    ``GitPrAdapter`` contract, so the look asks for no more than it uses.
    """

    def find_pr(self, *, branch: str) -> str | None:
        """The open pull request of a branch, or None."""
        ...


def issue_records(store: FileLogStore, number: int | None) -> list[LogRecord]:
    """An issue's log records, newest last, with no store when no issue is named.

    A log that cannot be read is no follow, so any failure reads as no records.
    """
    if number is None:
        return []
    records: list[LogRecord] = []
    with contextlib.suppress(Exception):
        records = store.read_all()
    return [record for record in records if record.issue == number]


def _utc_ts(moment: datetime) -> str:
    """One moment as the record's UTC time form, ``YYYY-MM-DDTHH:MM:SSZ``."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


#: The branch slug's longest run of whole words (GIT-R1).
_SLUG_MAX = 30


def _branch_slug(text: str) -> str:
    """The issue's branch slug (GIT-R1): whole words that fit in 30 characters."""
    slug = "-".join(part for part in text.lower().split() if part)
    cleaned = _HYPHENS.sub("-", slug).strip("-")
    words = cleaned.split("-") if cleaned else []
    kept: list[str] = []
    length = 0
    for word in words:
        extra = len(word) + (1 if kept else 0)
        if length + extra > _SLUG_MAX:
            break
        kept.append(word)
        length += extra
    if not kept and words:
        return words[0][:_SLUG_MAX]
    return "-".join(kept) if kept else "issue"


_HYPHENS = re.compile(r"[^a-z0-9]+")
_SHORT_NAME = re.compile(r"^Short name:\s*(.+)$", re.MULTILINE)


def _delivery_branch_for(number: str, title: str, body: str) -> str:
    """One issue's one branch (GIT-R1/GIT-R2): ``devorg/<n>-<slug>``."""
    short = _SHORT_NAME.search(body)
    text = short.group(1).strip() if short else title
    return f"devorg/{number}-{_branch_slug(text)}"


def _git_bin() -> str:
    """The git executable's absolute path (S607: no partial path)."""
    found = shutil.which("git")
    if not found:
        msg = "git is not installed"
        raise DeliveryError(msg)
    return found


def _workspace_has_branch(workspace: pathlib.Path, number: str) -> bool:
    """Whether the working copy holds a delivery branch of one issue."""
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [_git_bin(), "-C", str(workspace), "branch", "--list", f"devorg/{number}-*"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return bool(done.stdout.strip())


def _seamed_issues(
    board: BoardAdapter,
    github: _PrFinder,
    workspace: pathlib.Path | None,
) -> list[BoardIssue]:
    """The board folder's open issues as the selector sees them.

    A delivery branch in the working copy or an open pull request in the
    GitHub folder is the durable lease (A05): an issue holding either is
    not eligible, so a later look never starts a second delivery for it.
    """
    raws = [raw for raw in board.fetch_changes() if _is_open(raw)]
    open_numbers = {str(raw["external_id"]) for raw in raws}
    return [_seamed_issue(raw, open_numbers, github, workspace) for raw in raws]


def _is_open(raw: dict[str, object]) -> bool:
    """Whether the board holds the issue open; one without a state is open."""
    return str(raw.get("state") or "OPEN").upper() == "OPEN"


def _seamed_issue(
    raw: dict[str, object],
    open_numbers: set[str],
    github: _PrFinder,
    workspace: pathlib.Path | None,
) -> BoardIssue:
    """One open issue of the board folder, with what already holds it."""
    number = str(raw["external_id"])
    title = str(raw.get("title") or "")
    body = str(raw.get("body") or "")
    branch = _delivery_branch_for(number, title, body)
    return BoardIssue(
        external_id=number,
        title=title,
        labels=_label_set(raw.get("labels")),
        has_open_pr=github.find_pr(branch=branch) is not None,
        has_branch=workspace is not None and _workspace_has_branch(workspace, number),
        body=body,
        dependencies=_dependency_states(body, open_numbers),
    )


def _label_set(labels: object) -> frozenset[str]:
    """The issue's labels; anything but a list reads as none."""
    if not isinstance(labels, list):
        return frozenset()
    return frozenset(str(label) for label in labels)


def _dependency_states(body: str, open_numbers: set[str]) -> dict[str, str]:
    """Each issue under "## Depends on", resolved the way the real board does.

    A dependency still open holds the issue; a dependency the folder does not
    hold open is closed and counts as done.
    """
    states = dependency_states(body, open_numbers=open_numbers)
    return {dep: ("completed" if state == UNREADABLE else state) for dep, state in states.items()}
