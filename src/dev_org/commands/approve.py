"""The ``approve`` command: carry out an issue's newest split proposal.

``dev-org approve <issue>`` is the operator's yes (BOARD-R30): the session
proposes the split on the issue, and this command carries that newest
proposal out exactly once through the core split service -- creating each
new slice, rewriting the old issue, writing the ``answered`` comment, and
taking ``needs:split`` off. Choosing the GitHub board adapter and its
credentials is this caller's job; the core service knows only the
:class:`~dev_org.core.split.SplitBoard` contract (ADR-DEV-012).
``--dry-run`` prints the parts that would be created and writes nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import failed, issue_arg, unreachable, wrong_state
from dev_org.core.split import ApproveResult, SplitBoard, SplitError, carry_out_split

if TYPE_CHECKING:
    import argparse


def _board_for(repo: str) -> SplitBoard | None:
    """The GitHub board split writes go through, or None without credentials.

    The adapter is imported here, at the composition edge, so the core
    service never names it. A ``local:`` repository has no split surface:
    creating issues with labels and milestones is the GitHub adapter's
    contract, so it is refused by name rather than half-done.
    """
    if repo.startswith("local:"):
        return None
    app_id = service._read_key("GITHUB_APP_ID")
    if not app_id or not service.PEM_FILE.exists():
        return None
    from dev_org.gateway.github import GitHubAdapter  # noqa: PLC0415 - composition edge

    adapter: GitHubAdapter = GitHubAdapter(app_id=int(app_id), private_key_path=service.PEM_FILE, repo=repo)
    return adapter


def approve(args: argparse.Namespace) -> int:  # noqa: PLR0911 - one refusal branch per gate
    """Carry out the newest split proposal of one issue (BOARD-R30).

    ``dev-org approve 16`` reads the newest ``devorg:split`` proposal on
    #16 and carries it out exactly once: new slices are created, #16 keeps
    only its own criteria with a line naming what moved, the ``answered``
    comment is written, and ``needs:split`` comes off the issue and its
    pull request. For an umbrella no part keeps, ``ready`` also comes off
    so the loop never picks the whole issue (BOARD-R14), and a
    ``## Split into`` list is appended. With no proposal it changes
    nothing and says to split by hand; while a delivery of the issue is in
    flight it refuses and creates nothing. ``--dry-run`` shows the parts
    that would be created without writing.
    """
    number = str(issue_arg(getattr(args, "issue", "") or None, command="approve"))
    # DEL-R23: an engine session never approves. The attempt mark in this
    # process's environment is refused with exit code 4 before any board write.
    attempt_refusal = service._gate_attempt_mark("approve")
    if attempt_refusal:
        return attempt_refusal
    service._gate_privileged("approve")
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    board = _board_for(repo)
    if board is None:
        raise unreachable(
            "the GitHub board cannot be read",
            why="no GitHub repository or GitHub App credentials are set up here",
            next_step="dev-org doctor",
        )
    try:
        outcome = carry_out_split(
            board, number, now=datetime.now(UTC), dry_run=bool(getattr(args, "dry_run", False))
        )
    except SplitError as error:
        raise wrong_state(
            f"#{number} cannot be approved",
            why=str(error),
            next_step=f"dev-org show {number}",
        ) from error
    except RuntimeError as error:
        raise failed(
            f"#{number} cannot be approved",
            why=str(error),
            next_step=f"run dev-org approve {number} again to go on where it stopped",
        ) from error
    print(_result_line(outcome))  # noqa: T201
    return 0


def _result_line(result: ApproveResult) -> str:
    """One line saying what an approve run did (or would do, dry)."""
    if result.status == "already_done":
        created = ", ".join(f"#{number}" for _, number in result.created)
        suffix = f" ({created})" if created else ""
        return (
            f"dev-org approve: the split of #{result.issue} was already carried out"
            f"{suffix}; nothing created twice."
        )
    if result.status == "planned":
        parts = ", ".join(f"part {part}" for part in result.planned_parts)
        suffix = f" ({parts})" if parts else ""
        return (
            f"dev-org approve: would carry out the split of #{result.issue}"
            f"{suffix}; dry run, nothing written."
        )
    if result.created:
        created = ", ".join(f"#{number}" for _, number in result.created)
        return f"dev-org approve: split #{result.issue} into {created}."
    return f"dev-org approve: carried out the proposal for #{result.issue}."


__all__ = ["approve"]
