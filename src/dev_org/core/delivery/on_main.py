"""End a delivery whose branch adds nothing to main, and close its issue (issue #2335).

On 21 December the delivery of issue #2281 asked GitHub to open a pull
request for a branch with no commits of its own, and GitHub refused with
"No commits between main and" the branch. The work had already landed
under another issue's pull request, so the issue stayed open, was picked
again, and ended as a failure until a person closed it.

After the rebase onto main, a branch with no commits ahead of main never
reaches GitHub's pull request call. The delivery ends as "already on main":
it finds the commit on main that carries the work (the branch's own commit
whose subject main repeats, or else main's last commit touching the issue's
expected files), asks the gateway which merged pull request brought that
commit, and closes the issue with a comment naming it.

The core knows only the gateway's contracts below; how GitHub answers them is
the adapter's business (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.board_files import expected_files

if TYPE_CHECKING:
    from collections.abc import Callable

    Git = Callable[..., str]

#: The outcome and the ending step a delivery already on main reports.
ON_MAIN = "already_on_main"


@runtime_checkable
class CommitPullGateway(Protocol):
    """Which merged pull request brought one commit onto main."""

    def merged_pr_for_commit(self, sha: str) -> str | None:
        """The merged pull request's number that carries ``sha``, or None."""
        ...


@runtime_checkable
class IssueCloseGateway(Protocol):
    """Comment on an issue and close it."""

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change the issue's state (here: closed)."""
        ...


@dataclass(frozen=True)
class Branch:
    """The delivery's branch: its name, its head before the rebase, and the issue's body.

    ``cut_short`` is the reason the engine stopped early, or empty: a run cut
    short with nothing committed keeps its own draft path and is never read
    as work already on main.
    """

    external_id: str
    name: str
    before: str
    issue_body: str
    cut_short: str = ""


def _base(git: Git) -> str:
    """Main as the delivery compares against it: origin's copy when there is a remote."""
    return "origin/main" if git("remote").strip() else "main"


def nothing_ahead(git: Git, branch: str) -> bool:
    """True when ``branch`` has no commit that main lacks."""
    return git("rev-list", "--count", f"{_base(git)}..{branch}").strip() == "0"


def carrier_commit(git: Git, branch: Branch) -> str | None:
    """The commit on main that carries the branch's work, or None when none is found."""
    base = _base(git)
    for subject in git("log", "--format=%s", f"{base}..{branch.before}").splitlines():
        found = git("log", "-n1", "--format=%H", "--fixed-strings", f"--grep={subject}", base).strip()
        if subject.strip() and found:
            return found
    files = sorted(expected_files(branch.issue_body))
    if not files:
        return None
    return git("log", "-n1", "--format=%H", base, "--", *files).strip() or None


def closing_comment(pr: str | None, sha: str | None) -> str:
    """The comment that closes the issue, naming the merged pull request when known."""
    if pr:
        where = f"pull request #{pr} (commit `{sha}`)" if sha else f"pull request #{pr}"
        return (
            f"This issue's work is already on main: it landed in the merged {where}. "
            "The delivery's branch had no commits of its own, so no pull request was opened. "
            "Closed as done; reopen it if the work is not complete."
        )
    return (
        "This issue's work is already on main: the delivery's branch had no commits of its own, "
        "so no pull request was opened. No merged pull request was found for it. "
        "Closed as done; reopen it if the work is not complete."
    )


def ending(result: dict[str, object]) -> dict[str, str]:
    """The reason and step a finished delivery's ``delivery.ended`` names, from its summary."""
    if result.get("outcome") == ON_MAIN:
        return {"reason": str(result.get("reason")), "step": ON_MAIN}
    opened = "opened a draft pull request" if result.get("draft") else "opened a pull request"
    return {"reason": opened, "step": "opened"}


def end_on_main(git: Git, gateway: object, branch: Branch) -> dict[str, object] | None:
    """Close the issue when the branch adds nothing to main; the delivery's summary, or None."""
    if branch.cut_short or not nothing_ahead(git, branch.name):
        return None
    sha = carrier_commit(git, branch)
    pr = gateway.merged_pr_for_commit(sha) if sha and isinstance(gateway, CommitPullGateway) else None
    if isinstance(gateway, IssueCloseGateway):
        gateway.add_issue_comment(branch.external_id, closing_comment(pr, sha))
        gateway.update_issue(branch.external_id, {"state": "closed"})
    named = f" in pull request #{pr}" if pr else ""
    return {
        "external_id": branch.external_id,
        "branch": branch.name,
        "pr": pr,
        "carrier": sha,
        "outcome": ON_MAIN,
        "complete": True,
        "draft": False,
        "partial": False,
        "reason": f"already on main{named}: the branch had no commits of its own",
    }
