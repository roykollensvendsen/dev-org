"""The board-owned object of BOARD-R41, for ``--json`` and a local board.

``--json`` prints the issue as one ``dev-org.issue.v1`` object and other
programs read it; a local board reads the same form for people. Nothing here
prints: the object is the data, and :mod:`dev_org.commands.status.show_render`
turns it into text or a view document.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, settings
from dev_org.core.show import show_object

if TYPE_CHECKING:
    from dev_org.gateway.local import LocalBoardAdapter


# --------------------------------------------------------------------------
# The board-owned object of BOARD-R41, for ``--json`` and a local board
# --------------------------------------------------------------------------


def issue_object(repo: str, number: str) -> dict[str, object] | None:
    """The issue's ``dev-org.issue.v1`` object, or None when it does not exist.

    When the issue has a pull request, the object's ``pull_request`` member
    is the ``dev-org.pull-request.v1`` object of GIT-R26, drawn from the
    GitHub seam (BOARD-R41).
    """
    row = _board_row(repo, number)
    if row is None:
        return None
    obj = show_object(row, issue=int(number), rows=_board_rows(repo))
    pr = _pull_request_member(int(number))
    if pr is not None:
        obj["pull_request"] = pr
    return obj


def local_object(repo: str, number: str) -> dict[str, object]:
    """The issue's object on a local board, for people; CLI-E13 when absent."""
    row = _board_row(repo, number)
    if row is None:
        raise cli_shell.no_such_issue(
            f"#{number} does not exist",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    return show_object(row, issue=int(number), rows=_board_rows(repo))


def _pull_request_member(issue: int) -> dict[str, object] | None:
    """The issue's ``dev-org.pull-request.v1`` object, or None when it has none.

    Only an issue with an open or merged pull request carries the member; an
    issue dev-org has not opened a pull request for has no ``pull_request``
    key at all (GIT-R26). The GitHub seam (``DEVORG_GITHUB_DIR``) or the
    real GitHub adapter is the source of the GitHub-read fields; every value
    it cannot read is ``null``/``unknown``.
    """
    from dev_org.gateway.github_dir import GitHubDirAdapter  # noqa: PLC0415 - composition edge

    directory = os.environ.get("DEVORG_GITHUB_DIR") or None
    if directory:
        adapter = GitHubDirAdapter(directory)
        branch = _branch_for_issue(adapter, issue)
        if not branch:
            return None
        pr_number = _pr_number_for_branch(adapter, branch)
        if pr_number is None:
            return None
        record = adapter.read_pr(pr_number)
        return _from_seam(record, issue=issue, branch=branch, pr_number=pr_number)
    return None


def _branch_for_issue(adapter: object, issue: int) -> str | None:
    """The delivery branch for an issue, read back from the seam's pull requests.

    The branch derives from the issue (``devorg/<issue>-<slug>``), but the
    slug is the issue title's words, which the pull-request seam holds. This
    finds the first pull request whose branch names the issue, so the show
    command needs no separate slug source.
    """
    all_prs = getattr(adapter, "_all_prs", None)
    openings = all_prs() if callable(all_prs) else {}
    prefixes = (f"devorg/{issue}-", f"devorg-t-GH-{issue}-")
    for opening in openings.values():
        branch = str((opening or {}).get("headRefName") or "")
        if branch.startswith(prefixes):
            return branch
    return None


def _pr_number_for_branch(adapter: object, branch: str) -> str | None:
    """The pull request number for a branch, whether open or merged.

    ``find_pr`` matches only an open pull request, but ``show`` reads a merged
    pull request too (GIT-E16 reads the object after the merge). This scans the
    seam's pull requests for the branch whatever its state.
    """
    all_prs = getattr(adapter, "_all_prs", None)
    openings = all_prs() if callable(all_prs) else {}
    for number, opening in openings.items():
        if str((opening or {}).get("headRefName") or "") == branch:
            return str(number)
    return None


def _from_seam(record: Mapping[str, object], *, issue: int, branch: str, pr_number: str) -> dict[str, object]:
    """One ``dev-org.pull-request.v1`` object from the seam's PR record.

    ``author``, ``draft``, ``labels`` and the merged state come from GitHub
    (the seam's ``pulls/<n>.json``); the rest of the object is dev-org's own
    record and so stays known. A value GitHub alone could report — the
    opener's identity when the seam does not hold it — reads ``null``.
    """
    from dev_org.core.pull_request import merge_object, pull_request_object  # noqa: PLC0415 - the object builder

    record = record or {}
    merged = str(record.get("state") or "") == "MERGED"
    return pull_request_object(
        number=pr_number,
        issue=issue,
        read_at=datetime.now(UTC).isoformat(),
        github="ok",
        maker="dev-org",
        author=None,
        opened_at=None,
        title=str(record.get("title") or ""),
        branch=branch,
        protected=None,
        outcome="complete",
        draft=bool(record.get("isDraft") or False),
        labels=_seam_labels(record),
        last_line=None,
        needs_you=None,
        criteria=None,
        local_checks=None,
        checks=None,
        merge=merge_object(
            state="merged" if merged else "waits_for_checks",
            at=None,
            by=None,
            method="rebase" if merged else None,
            rule=None,
            approved_by=None,
        ),
        commits=None,
    )


def _seam_labels(record: Mapping[str, object]) -> list[str] | None:
    """The pull request's label names as the seam holds them, or None when it holds none."""
    raw_labels = record.get("labels")
    if not isinstance(raw_labels, list):
        return None
    return [str(label.get("name") or label) for label in raw_labels if isinstance(label, Mapping)]


def _local_board(directory: str) -> LocalBoardAdapter:
    """The file-backed board adapter for ``dev-org show --repo local:<dir>``."""
    from dev_org.gateway.local import LocalBoard, LocalBoardAdapter  # noqa: PLC0415 - composition edge

    return LocalBoardAdapter(board=LocalBoard(directory))


def _board_row(repo: str, number: str) -> dict[str, object] | None:
    """The issue as the board holds it, or None when it does not exist."""
    if repo.startswith("local:"):
        try:
            return _local_board(repo.removeprefix("local:")).read_issue(number)
        except KeyError:
            return None
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        raise cli_shell.unreachable(
            "the GitHub board cannot be read",
            why="no GitHub App credentials are set up here",
            next_step="dev-org doctor",
        )
    from dev_org.gateway.github import GitHubAdapter  # noqa: PLC0415 - composition edge

    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
    try:
        return adapter.read_issue(number)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error


def _board_rows(repo: str) -> list[dict[str, object]]:
    """Every issue the board holds, for an epic's children."""
    if not repo.startswith("local:"):
        return []
    try:
        return _local_board(repo.removeprefix("local:")).fetch_changes()
    except Exception:  # noqa: BLE001 - an epic without a readable board says so as null
        return []
