"""The issues on each module and how far each has come, for the Hotspots view (issue #3096).

An issue is on a module when its ``## Expected files`` name a source file of
it. The state is worked out from the board, the pull requests that close the
issue, and the claims the live attempts on this machine hold. The rule is that
of the approved demo ``docs/design/tui-demo/quality_draft_measure.py``. An epic
is left out: it names files for its steps, and the steps carry the work.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org import gh_auth, hub_repo
from dev_org.core.attempt_claim import live_holder
from dev_org.core.board_files import expected_files
from dev_org.core.labels import TYPE_EPIC_LABEL
from dev_org.core.quality.deliveries import source_module
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

#: Every state, the strongest first.
STATES = ("working", "pr", "ready", "merged")
#: An issue merged longer ago than this is no longer work on the module; the view's own 30 days.
RECENT = timedelta(days=30)
#: The board reads: the open issues, the newest closed ones, and the newest pull requests.
_ISSUE_FIELDS = "number,title,state,labels,body,closedAt"
_READS = (
    ("issue", "open", "500", _ISSUE_FIELDS),
    ("issue", "closed", "500", _ISSUE_FIELDS),
    ("pr", "all", "500", "number,state,closingIssuesReferences"),
)
_TIMEOUT_S = 30


def _is_epic(issue: dict[str, Any]) -> bool:
    return any(label.get("name") == TYPE_EPIC_LABEL for label in issue.get("labels") or [])


def _closing(prs: Iterable[dict[str, Any]], state: str) -> dict[int, int]:
    """Each issue a pull request in ``state`` closes, with that pull request's number."""
    return {
        int(ref["number"]): int(pr["number"])
        for pr in prs
        if pr.get("state") == state
        for ref in pr.get("closingIssuesReferences") or []
    }


def _recent(issue: dict[str, Any], now: datetime) -> bool:
    try:
        closed = datetime.fromisoformat(str(issue.get("closedAt") or ""))
    except ValueError:
        return False
    return now - closed <= RECENT


def _modules(body: str) -> set[str]:
    """The modules whose source files the issue's body names."""
    paths = (name.split()[0].strip("`,") for name in expected_files(body))
    return {module for module in map(source_module, paths) if module}


def by_module(
    issues: Iterable[dict[str, Any]],
    prs: Collection[dict[str, Any]],
    claimed: Collection[int],
    now: datetime,
) -> dict[str, list[dict[str, Any]]]:
    """Per module, its issues as ``issue``, ``state`` and ``pr``: strongest state first, then newest."""
    open_pr, merged_pr = _closing(prs, "OPEN"), _closing(prs, "MERGED")

    def state_of(issue: dict[str, Any]) -> str | None:
        number = int(issue["number"])
        if issue.get("state") != "OPEN":
            return "merged" if number in merged_pr and _recent(issue, now) else None
        if number in claimed:
            return "working"
        return "pr" if number in open_pr else "ready"

    found: dict[str, list[dict[str, Any]]] = {}
    for issue in issues:
        state = None if _is_epic(issue) else state_of(issue)
        if state is None:
            continue
        number = int(issue["number"])
        item = {"issue": number, "state": state, "pr": open_pr.get(number) or merged_pr.get(number)}
        for module in _modules(str(issue.get("body") or "")):
            found.setdefault(module, []).append(item)
    for items in found.values():
        items.sort(key=lambda item: (STATES.index(item["state"]), -item["issue"]))
    return found


def _listed(gh: str, repo: str, read: tuple[str, str, str, str]) -> list[dict[str, Any]] | None:
    """One ``gh`` list of issues or pull requests; None when GitHub cannot say."""
    kind, state, limit, fields = read
    command = [gh, kind, "list", "-R", repo, "--state", state, "--limit", limit, "--json", fields]
    try:
        answer = gh_auth.run_gh(command, repo=repo, timeout=_TIMEOUT_S)
        rows = json.loads(answer.stdout) if answer.returncode == 0 else None
    except OSError, subprocess.SubprocessError, ValueError:
        return None
    return rows if isinstance(rows, list) else None


def read(repo: str | None = None) -> dict[str, list[dict[str, Any]]] | None:
    """The work on each module of the hub's repository now; None when the board cannot be read."""
    repo = repo or hub_repo.hub_repository()
    gh = shutil.which("gh")
    if not gh or repo.startswith("local:"):
        return None
    lists = []
    for wanted in _READS:
        rows = _listed(gh, repo, wanted)
        if rows is None:
            return None  # half a board would show a module in work as neglected
        lists.append(rows)
    opened, closed, prs = lists
    claims = forms.claims_dir()
    claimed = {int(i["number"]) for i in opened if live_holder(claims, f"GH-{i['number']}")}
    return by_module([*opened, *closed], prs, claimed, datetime.now(UTC))
