"""Which issues already work on each module of the code, for the Hotspots view (issue #3096).

An issue names the files it expects to change. Those that lie in a module make
the issue that module's work, in one of four states: an attempt runs on it now,
a pull request is open for it, it is open and waits, or it was merged lately.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.observe.quality.quality.measure import module_of
from dev_org.foundation.state import forms
from dev_org.foundation.support import hub_repo
from dev_org.model.names.labels import TYPE_EPIC_LABEL
from dev_org.model.slices.slice_parser import parse_issue
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable

    Record = dict[str, Any]

#: The states of a piece of work, the strongest first.
STATES = ("working", "pr", "ready", "merged")
#: A merge older than this is no longer news about its module.
RECENT_DAYS = 3
SOURCE = "src/dev_org/"
#: The board reads the states are made from: what to list, in which state, and its fields.
_ISSUE_FIELDS = "number,labels,body"
_PR_FIELDS = "number,mergedAt,closingIssuesReferences"
_READS = (
    ("issue", "open", _ISSUE_FIELDS),
    ("issue", "closed", _ISSUE_FIELDS),
    ("pr", "open", _PR_FIELDS),
    ("pr", "merged", _PR_FIELDS),
)


def _modules(body: str) -> set[str]:
    """The modules whose Python files an issue's body expects to change."""
    return {
        module_of(Path(path).relative_to(SOURCE))
        for path in parse_issue(body).expected_files
        if path.startswith(SOURCE) and path.endswith(".py")
    }


def _closed_by(prs: Iterable[Record]) -> dict[int, int]:
    """Each issue the pull requests close, with the number of the one closing it."""
    return {int(ref["number"]): int(pr["number"]) for pr in prs for ref in pr["closingIssuesReferences"]}


def _is_epic(issue: Record) -> bool:
    """An epic names files for its steps; the steps carry the work."""
    return any(label["name"] == TYPE_EPIC_LABEL for label in issue["labels"])


def by_module(
    open_issues: Iterable[Record],
    closed_issues: Iterable[Record],
    open_prs: Iterable[Record],
    merged_prs: Iterable[Record],
    claimed: Collection[int],
) -> dict[str, list[Record]]:
    """Per module, the work on it: the strongest state first, and the newest issue first within a state.

    ``claimed`` holds the numbers of the issues a live attempt works on.
    """
    in_review, merged = _closed_by(open_prs), _closed_by(merged_prs)
    found: dict[str, list[Record]] = defaultdict(list)

    def add(issue: Record, state: str, pr: int | None) -> None:
        for module in _modules(str(issue["body"] or "")):
            found[module].append({"issue": int(issue["number"]), "state": state, "pr": pr})

    for issue in open_issues:
        number = int(issue["number"])
        if not _is_epic(issue):
            waiting = "pr" if number in in_review else "ready"
            add(issue, "working" if number in claimed else waiting, in_review.get(number))
    for issue in closed_issues:
        if int(issue["number"]) in merged and not _is_epic(issue):
            add(issue, "merged", merged[int(issue["number"])])
    return {
        module: sorted(work, key=lambda w: (STATES.index(w["state"]), -w["issue"]))
        for module, work in found.items()
    }


def _lately(prs: Iterable[Record], now: datetime) -> list[Record]:
    """The pull requests merged in the last :data:`RECENT_DAYS`."""
    since = now - timedelta(days=RECENT_DAYS)
    return [pr for pr in prs if datetime.fromisoformat(pr["mergedAt"]) >= since]


def _claimed(issues: Iterable[Record]) -> set[int]:
    """The issues an attempt that still runs on this machine holds."""
    root = forms.claims_dir()
    return {
        int(issue["number"]) for issue in issues if attempt_claim.live_holder(root, f"GH-{issue['number']}")
    }


def _listed(
    gh: str, repo: str, run: Callable[..., subprocess.CompletedProcess[str]], read: tuple[str, str, str]
) -> list[Record]:
    """One board list; raises ``OSError`` or ``ValueError`` when GitHub does not answer it."""
    kind, state, fields = read
    done = run(
        [gh, kind, "list", "-R", repo, "--state", state, "--limit", "500", "--json", fields],
        repo=repo,
        timeout=20,
    )
    if done.returncode != 0:
        message = f"cannot list the {state} {kind}s of {repo}"
        raise OSError(message)
    listed: list[Record] = json.loads(done.stdout)
    return listed


def read(
    repo: str | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] = gh_app_run.run_gh,
    now: datetime | None = None,
) -> dict[str, list[Record]] | None:
    """The work on each module right now, or None when the board could not be read.

    None is not the same as no work: a view must not call a module neglected
    because GitHub did not answer. The lists take seconds, so call it off the
    screen's own thread.
    """
    repo = repo or hub_repo.hub_repository()
    gh = shutil.which("gh")
    if not gh or repo.startswith("local:"):
        return None
    try:
        with ThreadPoolExecutor(len(_READS)) as pool:
            open_issues, closed_issues, open_prs, merged_prs = pool.map(
                lambda one: _listed(gh, repo, run, one), _READS
            )
    except OSError, ValueError, subprocess.SubprocessError:
        return None
    merged = _lately(merged_prs, now or datetime.now(UTC))
    return by_module(open_issues, closed_issues, open_prs, merged, _claimed(open_issues))
