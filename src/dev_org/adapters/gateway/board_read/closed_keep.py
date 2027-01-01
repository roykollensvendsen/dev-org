"""Keep each issue or pull request the board read sees close, in dev-org's records (issue #4681).

A complete board read names every open issue and open pull request. A number
the last complete read saw open that this one does not has closed, so it is
read once from GitHub and kept by :mod:`dev_org.foundation.archive.backlog.archive`, which a
later lookup reads without GitHub. Best effort: a failed read keeps nothing.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.foundation.archive.backlog import archive

if TYPE_CHECKING:
    from collections.abc import Collection

    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner

#: The most closed tasks one look reads, so a first look on a big board stays short.
MOST_PER_LOOK = 20
#: The fields asked of GitHub for one closed task.
_FIELDS = "number,title,body,labels,state,closedAt,url"


def keep_closed(gh_path: str, repo: str, open_now: Collection[int], *, run: GhRunner) -> list[int]:
    """Read and keep each task that has left the open ones since the last read; return the kept numbers."""
    kept: list[int] = []
    for number in archive.left_open(open_now)[:MOST_PER_LOOK]:
        if archive.find_kept(number) is not None:
            continue
        entry = read_closed(gh_path, repo, number, run=run)
        if entry is not None and archive.keep(entry):
            kept.append(number)
    return kept


def read_closed(gh_path: str, repo: str, number: int, *, run: GhRunner) -> dict[str, Any] | None:
    """One task from GitHub in the record's shape, or None when unreadable or still open."""
    probe = run([gh_path, "issue", "view", str(number), "-R", repo, "--json", _FIELDS], repo=repo)
    if probe.returncode != 0:
        return None
    try:
        answer = json.loads(probe.stdout)
    except ValueError:
        return None
    if not isinstance(answer, dict) or str(answer.get("state") or "").upper() == "OPEN":
        return None
    return _entry(number, answer)


def _entry(number: int, answer: dict[str, Any]) -> dict[str, Any]:
    """The record one GitHub answer becomes; the address tells an issue from a pull request."""
    labels = [str(label.get("name")) for label in answer.get("labels") or [] if isinstance(label, dict)]
    return {
        "number": number,
        "kind": "pull_request" if "/pull/" in str(answer.get("url") or "") else "issue",
        "title": str(answer.get("title") or ""),
        "body": str(answer.get("body") or ""),
        "labels": sorted(labels),
        "state": str(answer.get("state") or "").lower(),
        "closed_at": answer.get("closedAt"),
    }


__all__ = ["MOST_PER_LOOK", "keep_closed", "read_closed"]
