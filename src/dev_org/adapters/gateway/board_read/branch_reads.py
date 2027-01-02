"""The files each pushed dev-org branch with no pull request changed (issue #6854).

BOARD-R16 and DEL-R15 say another issue's pushed branch holds the files it
changed until it merges or closes. PR #6101 made an open pull request hold its
files; a branch dev-org pushed but never opened a pull request for held none.
One GraphQL call lists the ``devorg/`` branches and whether any pull request
ever came from each; a branch with none, for an open issue, is compared with
the default branch. A failed read holds nothing, as a missing pull request
read does.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.model.board.board_holds import BranchFiles, branch_of
from dev_org.model.names.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Collection

    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner

#: Only these branches hold files; a person's branch never does (issue #6854 AC3).
PREFIX = "devorg/"
#: The most branches one look lists, and the most it compares.
LIST_LIMIT = 100
COMPARE_LIMIT = 20

_REFS = (
    "defaultBranchRef {{ name }}"
    ' refs(refPrefix: "refs/heads/{prefix}", first: {limit}) {{'
    " nodes {{ name associatedPullRequests {{ totalCount }} }} }}"
)


def files_of_bare_branches(
    gh_path: str, repo: str, open_numbers: Collection[str], *, run: GhRunner
) -> dict[str, frozenset[str]]:
    """Issue number to the files its pushed ``devorg/`` branch changed, when no pull request came from it."""
    answer = _ask(run, [gh_path, "api", "graphql", "-f", f"query={_query(repo)}"], repo)
    base, branches = _bare_branches(answer)
    named = ((issue_number_from_branch(branch) or "", branch) for branch in branches)
    wanted = [(number, branch) for number, branch in named if number in open_numbers]
    held: dict[str, frozenset[str]] = {}
    for number, branch in wanted[:COMPARE_LIMIT]:
        files = _changed_files(_ask(run, [gh_path, "api", f"repos/{repo}/compare/{base}...{branch}"], repo))
        if files:
            held[number] = _joined(held.get(number), files, branch)
    return held


def _joined(before: frozenset[str] | None, files: frozenset[str], branch: str) -> BranchFiles:
    """The files one issue's branches changed, named by every branch that changed them (issue #6869)."""
    if before is None:
        return BranchFiles(files, branch)
    return BranchFiles(before | files, f"{branch_of(before)}, {branch}")


def _query(repo: str) -> str:
    """The one query listing the dev-org branches and the pull requests each has had."""
    owner, name = repo.split("/", maxsplit=1)
    fields = _REFS.format(prefix=PREFIX, limit=LIST_LIMIT)
    return f'query {{ repository(owner: "{owner}", name: "{name}") {{ {fields} }} }}'


def _ask(run: GhRunner, command: list[str], repo: str) -> object:
    """GitHub's parsed answer to one call, or None when it did not answer."""
    try:
        probe = run(command, repo=repo)
        return json.loads(probe.stdout) if probe.returncode == 0 else None
    except OSError, subprocess.SubprocessError, ValueError, TypeError:
        return None


def _bare_branches(answer: object) -> tuple[str, list[str]]:
    """The default branch and the full names of the dev-org branches no pull request ever came from."""
    data = answer.get("data") if isinstance(answer, dict) else None
    found = data.get("repository") if isinstance(data, dict) else None
    if not isinstance(found, dict):
        return "", []
    default = found.get("defaultBranchRef")
    base = str(default.get("name") or "") if isinstance(default, dict) else ""
    return (base, _bare_names(found.get("refs"))) if base else ("", [])


def _bare_names(refs: object) -> list[str]:
    """The full names of the listed branches no pull request ever came from."""
    nodes = refs.get("nodes") if isinstance(refs, dict) else None
    return [PREFIX + str(node.get("name")) for node in nodes or [] if _never_had_pr(node)]


def _never_had_pr(node: object) -> bool:
    """Whether a listed branch has a name and no pull request, open, merged or closed, came from it."""
    if not isinstance(node, dict) or not node.get("name"):
        return False
    prs = node.get("associatedPullRequests")
    return isinstance(prs, dict) and prs.get("totalCount") == 0


def _changed_files(answer: object) -> frozenset[str]:
    """The file names a compare answer lists, or none."""
    files = answer.get("files") if isinstance(answer, dict) else None
    names = (entry.get("filename") for entry in files or [] if isinstance(entry, dict))
    return frozenset(str(name) for name in names if name)


__all__ = ["COMPARE_LIMIT", "LIST_LIMIT", "PREFIX", "files_of_bare_branches"]
