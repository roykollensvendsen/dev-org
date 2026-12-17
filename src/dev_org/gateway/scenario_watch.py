"""The ``gh`` case watch behind ``dev-org scenario run`` (issue #1348).

It offers the ``CaseWatch`` contract of ``dev_org.core.scenario_run``: an
issue closed as completed counts as merged, one closed otherwise as refused.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime

from dev_org.core.scenario_run import CaseObservation
from dev_org.gh_auth import run_gh


def _stamp(value: object) -> float | None:
    """An ISO time from ``gh`` as epoch seconds, or None."""
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value).timestamp()


class GhCaseWatch:
    """Reads one issue's outcome in a test project through ``gh``."""

    def __init__(self, repo: str) -> None:
        """Bind the watch to ``owner/name``."""
        self._gh = shutil.which("gh") or "gh"
        self._repo = repo

    def observe(self, number: str) -> CaseObservation:
        """The issue's outcome; pending while it is open or ``gh`` cannot answer."""
        fields = "state,stateReason,closedAt"
        done = run_gh(
            [self._gh, "issue", "view", number, "--repo", self._repo, "--json", fields], repo=self._repo
        )
        if done.returncode != 0:
            return CaseObservation()
        data = json.loads(done.stdout or "{}")
        if data.get("state") != "CLOSED":
            return CaseObservation()
        outcome = "merged" if data.get("stateReason") == "COMPLETED" else "refused"
        return CaseObservation(outcome=outcome, merged=_stamp(data.get("closedAt")))
