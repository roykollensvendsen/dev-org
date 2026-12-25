"""Read the line count on the default branch of each expert an issue names.

The ready check and the loop both refuse an issue whose criterion asks to
grow an expert already at its line limit (issue #2525); this is the read
that gives them the counts. Only an issue whose criteria name an expert
costs a call. A failed read leaves the file out, so the gate never guesses.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.expert_room import named_experts
from dev_org.core.slice_parser import parse_issue

if TYPE_CHECKING:
    from dev_org.core.adapter_contracts.gateway import GhRunner


def expert_lines(gh: str, repo: str, body: str, *, run: GhRunner) -> dict[str, int]:
    """Each named expert's line count on the default branch; a file that cannot be read is left out."""
    counts: dict[str, int] = {}
    for path in named_experts(parse_issue(body).criteria):
        probe = run(
            [gh, "api", f"repos/{repo}/contents/{path}", "-H", "Accept: application/vnd.github.raw"],
            repo=repo,
        )
        if probe.returncode == 0:
            counts[path] = len(probe.stdout.splitlines())
    return counts
