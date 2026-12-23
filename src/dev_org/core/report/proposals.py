"""Proposals: the one issue and pull request a round's changes travel through.

A proposal never changes the specification by itself (GEN-R9). The way the
specification gets better each round (GEN-R5) is that a round collects what
it would change, and dev-org carries all of it through one protected pull
request the owner approves -- never a quiet edit to the text. This module
opens that pair: one issue named ``Specification <version>: proposals of
iteration <n>``, and one pull request that closes it.

The specification is a protected class, so the pull request waits for the
owner's ``dev-org approve <issue>`` before it merges (GEN-R9, DEL-R22). This
module opens the pair and stops: it merges nothing and edits no specification
file. Holding the merge until the owner says yes is the merge policy's job
(the protected class of DEL-R22), not this module's; what this module owes is
that the pull request changes the protected paths and carries the proposals,
so the protected class will hold it.

The board and git surface is a contract this module names and the caller
supplies (the GitHub adapter at the composition edge, a stand-in in a test);
the core never names a concrete adapter (ADR-DEV-012). Opening the pair is
idempotent: a second call finds the issue and the pull request already open
and opens nothing twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The kinds a proposal may change (GEN-R5): the text, an example, or a rule
#: of work such as a limit or a check.
PROPOSAL_KINDS = ("text", "example", "rule")


class ProposalError(RuntimeError):
    """A proposal pair cannot be opened; the message says why."""


@runtime_checkable
class ProposalSurface(Protocol):
    """The board and git surface a proposal issue and pull request open through.

    These are the shapes the GitHub adapter already answers (``create_issue``,
    ``open_pr``, ``find_pr``, ``fetch_changes``); the core names the contract
    and the caller supplies the adapter (ADR-DEV-012).
    """

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues as the common work model (id, title, body)."""
        ...

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and milestone; return its number."""
        ...

    def find_pr(self, *, branch: str) -> str | None:
        """Find the existing pull request for a branch, or None (idempotent retry)."""
        ...

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one pull request for a branch and return its PR number."""
        ...


@dataclass(frozen=True)
class Proposal:
    """One proposed change to the specification (GEN-R5).

    ``text`` is the proposal as a line the owner reads. ``detail`` is
    optional context. ``kind`` says what it changes -- the text, an example,
    or a rule of work -- and is one of :data:`PROPOSAL_KINDS`.
    """

    text: str
    detail: str | None = None
    kind: str = "text"

    def __post_init__(self) -> None:
        """Refuse a proposal the owner could not act on."""
        if not self.text.strip():
            msg = "a proposal needs its text; an empty proposal changes nothing"
            raise ProposalError(msg)
        if self.kind not in PROPOSAL_KINDS:
            msg = f"a proposal changes one of {PROPOSAL_KINDS}, not {self.kind!r}"
            raise ProposalError(msg)

    def render(self, number: int) -> str:
        """The proposal as a numbered line of the list (GEN-E2's shape)."""
        line = f"  {number}   {self.text}"
        if self.detail:
            line = f"{line}\n         {self.detail}"
        return line


@dataclass(frozen=True)
class ProposalOutcome:
    """What opening the pair did: the issue, the pull request, and the wait.

    ``status`` is ``created`` when this call opened them or ``already_open``
    when they were open before. ``next_step`` is the owner's line: the
    approval the protected class waits for (GEN-R9).
    """

    status: str
    version: str
    iteration: int
    title: str
    issue: str
    pr: str
    next_step: str


def proposal_issue_title(version: str, iteration: int) -> str:
    """The one issue title GEN-R9 names for a round's proposals."""
    return f"Specification {version}: proposals of iteration {iteration}"


def proposal_branch(iteration: int) -> str:
    """The deterministic branch the proposal pull request opens on.

    The name is a function of the iteration alone, so a second call finds the
    same branch and opens nothing twice (idempotent retry, as ``find_pr``
    means it).
    """
    return f"devorg-spec-proposals-iteration-{iteration}"


def open_proposal_pull_request(  # noqa: PLR0913 - each input is a distinct caller-owned part of the pair
    surface: ProposalSurface,
    *,
    version: str,
    iteration: int,
    proposals: Sequence[Proposal],
    milestone: str | None = None,
    labels: tuple[str, ...] = (),
) -> ProposalOutcome:
    """Open the one proposal issue and the one pull request that closes it.

    The issue is named ``Specification <version>: proposals of iteration
    <n>`` (GEN-R9) and carries the proposals. The pull request opens on the
    iteration's deterministic branch, carries the same proposals in its body,
    and closes the issue. Nothing in the specification is changed here: the
    pull request is the vehicle, and the protected class holds it until the
    owner approves (GEN-R9, DEL-R22).

    A call that finds the issue or the pull request already open opens nothing
    twice and reports ``already_open``.
    """
    if not proposals:
        msg = "a proposal pull request needs at least one proposal to carry"
        raise ProposalError(msg)
    if not version.strip():
        msg = "a proposal pull request names the specification version it proposes for"
        raise ProposalError(msg)

    title = proposal_issue_title(version, iteration)
    branch = proposal_branch(iteration)

    issue = _find_issue_by_title(surface, title)
    status = "already_open" if issue is not None else "created"
    if issue is None:
        issue = surface.create_issue(
            title=title,
            body=_issue_body(version, iteration, proposals),
            labels=labels,
            milestone=milestone,
        )

    pr = surface.find_pr(branch=branch)
    if pr is None:
        pr = surface.open_pr(
            branch=branch,
            title=title,
            body=_pr_body(version, iteration, proposals, issue),
            draft=False,
            labels=labels,
        )

    return ProposalOutcome(
        status=status,
        version=version,
        iteration=iteration,
        title=title,
        issue=issue,
        pr=pr,
        next_step=f"dev-org approve {issue}",
    )


def _find_issue_by_title(surface: ProposalSurface, title: str) -> str | None:
    """The number of an open issue with this exact title, or None."""
    for issue in surface.fetch_changes():
        if str(issue.get("title") or "") == title:
            external_id = str(issue.get("external_id") or "")
            if external_id:
                return external_id
    return None


def _render_proposals(proposals: Sequence[Proposal]) -> str:
    """The proposals as a numbered list, the shape GEN-E2 prints."""
    return "\n".join(proposal.render(number) for number, proposal in enumerate(proposals, start=1))


def _issue_body(version: str, iteration: int, proposals: Sequence[Proposal]) -> str:
    """The issue body: the round's proposals, and that the pull request carries them."""
    lines = [
        f"Proposals for specification {version} from iteration {iteration}.",
        "",
        "A proposal never changes the specification by itself: the pull request",
        "carries these changes and the protected class holds it until the owner",
        "approves it (dev-org approve).",
        "",
        _render_proposals(proposals),
    ]
    return "\n".join(lines) + "\n"


def _pr_body(version: str, iteration: int, proposals: Sequence[Proposal], issue: str) -> str:
    """The pull request body: the proposals, the close line, and the wait."""
    lines = [
        f"Proposals for specification {version} from iteration {iteration}.",
        "",
        _render_proposals(proposals),
        "",
        "This pull request changes the specification, a protected class, so it",
        "waits for the owner's approval before it merges (GEN-R9, DEL-R22).",
        "",
        f"Closes #{issue}",
    ]
    return "\n".join(lines) + "\n"


__all__ = [
    "PROPOSAL_KINDS",
    "Proposal",
    "ProposalError",
    "ProposalOutcome",
    "ProposalSurface",
    "open_proposal_pull_request",
    "proposal_branch",
    "proposal_issue_title",
]
