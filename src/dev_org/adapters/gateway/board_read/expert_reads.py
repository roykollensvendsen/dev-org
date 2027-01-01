"""Read the line count on the default branch of each expert an issue names.

The ready check and the loop both refuse an issue whose criterion asks to
grow an expert already at its line limit (issue #2525); this is the read
that gives them the counts. Only an issue whose criteria name an expert
costs a call. A failed read leaves the file out, so the gate never guesses;
so does a read that runs past ``READ_TIMEOUT`` seconds (issue #5135).
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.model.slices.expert_names import named_experts

if TYPE_CHECKING:
    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner

#: How long, in seconds, the read of one expert file may take (DEL-R51).
READ_TIMEOUT = 30


def expert_lines(gh: str, repo: str, body: str, *, run: GhRunner) -> dict[str, int]:
    """Each named expert's line count on the default branch; a file that cannot be read is left out."""
    counts: dict[str, int] = {}
    for path in named_experts(body):
        try:
            probe = run(
                [gh, "api", f"repos/{repo}/contents/{path}", "-H", "Accept: application/vnd.github.raw"],
                repo=repo,
                timeout=READ_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            continue
        if probe.returncode == 0:
            counts[path] = len(probe.stdout.splitlines())
    return counts
