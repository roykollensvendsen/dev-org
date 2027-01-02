"""Main's runs and merges, and the watch's issue and revert, on GitHub (t-GH-1310).

The GitHub side of ``dev_org.core.merge.main_watch.main_watch_step.MainWatchGateway``: it reads
the recent workflow runs and merged pull requests on main, finds the watch's
open issue, files it, and opens a revert pull request through GitHub's own
revert mutation. It lives apart from ``github.py`` so that file does not grow.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Any

from dev_org.model.results.main_runs import NO_VERDICT, ClosedIssue, MainRun, Merge

if TYPE_CHECKING:
    from collections.abc import Sequence

    JSON = dict[str, Any]

#: How many recent runs and merges on main the watch reads each look.
_RECENT = 20

#: The workflow whose runs judge main (issue #3344). Reading every workflow let
#: twenty ``issue-check`` runs push the red ``checks`` run out of the window.
CHECKS_WORKFLOW = "checks.yml"

#: The title mark of the revert pull requests the watch opens.
REVERT_MARK = "Revert red main"

_REVERT = """
mutation($id: ID!, $title: String!, $body: String!) {
  revertPullRequest(input: {pullRequestId: $id, title: $title, body: $body}) {
    revertPullRequest { number }
  }
}
"""


def _when(text: object) -> dt.datetime:
    return dt.datetime.fromisoformat(str(text))


def _main_run(run: JSON) -> MainRun:
    """One workflow run as the watch sees it; a cancelled or skipped run is no verdict."""
    conclusion = str(run.get("conclusion") or "")
    green = conclusion == "success"
    verdict = conclusion not in NO_VERDICT
    failing = () if green or not verdict else (str(run.get("name") or "checks"),)
    return MainRun(
        str(run.get("head_sha") or ""),
        _when(run.get("updated_at")),
        green,
        failing,
        verdict=verdict,
        run_id=str(run.get("id") or ""),
        created=_when(run["created_at"]) if run.get("created_at") else None,
    )


class GitHubMainWatchMixin:
    """The main watch's reads and writes, mixed into ``GitHubAdapter``."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...
        def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]: ...
        def _graphql(self, query: str, variables: dict[str, object] | None = None) -> JSON: ...

    def main_runs(self) -> list[MainRun]:
        """The recent finished runs of the checks workflow on main; a failed one names only its workflow."""
        data = self._api(
            "GET",
            f"/repos/{self.repo}/actions/workflows/{CHECKS_WORKFLOW}/runs"
            f"?branch=main&event=push&status=completed&per_page={_RECENT}",
        )
        runs: list[MainRun] = []
        for run in data.get("workflow_runs") or []:
            if not isinstance(run, dict) or run.get("event") != "push":
                continue
            if run.get("status", "completed") != "completed":
                continue  # a run still going is no verdict (issue #3344)
            runs.append(_main_run(run))
        return runs

    def main_merges(self) -> list[Merge]:
        """The recent pull requests merged into main, with the files each changed."""
        path = (
            f"/repos/{self.repo}/pulls?state=closed&base=main&sort=updated&direction=desc&per_page={_RECENT}"
        )
        merges: list[Merge] = []
        for pr in self._api_list("GET", path):
            if not pr.get("merged_at"):
                continue
            number = int(pr["number"])
            files = self._api_list("GET", f"/repos/{self.repo}/pulls/{number}/files?per_page=100")
            merges.append(
                Merge(
                    number,
                    str(pr.get("merge_commit_sha") or ""),
                    _when(pr["merged_at"]),
                    str(pr.get("title") or ""),
                    tuple(str(f.get("filename") or "") for f in files),
                )
            )
        return merges

    def _open_titled(self, kind: str, mark: str) -> JSON | None:
        path = f"/repos/{self.repo}/{kind}?state=open&per_page=100"
        for item in self._api_list("GET", path):
            if str(item.get("title") or "").startswith(mark) and (
                kind == "pulls" or "pull_request" not in item
            ):
                return item
        return None

    def open_issue_titled(self, mark: str) -> str | None:
        """The number of the open issue whose title starts with ``mark``, if any."""
        item = self._open_titled("issues", mark)
        return None if item is None else str(item["number"])

    def open_issues_titled(self, mark: str) -> list[tuple[str, str]]:
        """Each open issue (no pull request) whose title starts with ``mark``, as ``(number, title)``."""
        path = f"/repos/{self.repo}/issues?state=open&per_page=100"
        return [
            (str(item["number"]), str(item.get("title") or ""))
            for item in self._api_list("GET", path)
            if "pull_request" not in item and str(item.get("title") or "").startswith(mark)
        ]

    def revert_pr_open(self) -> bool:
        """Whether a revert pull request the watch opened is still open."""
        return self._open_titled("pulls", REVERT_MARK) is not None

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File the watch's priority-1 issue; return its number."""
        made = self._api(
            "POST", f"/repos/{self.repo}/issues", body={"title": title, "body": body, "labels": list(labels)}
        )
        return str(made["number"])

    def close_main_issue(self, number: str, *, comment: str) -> None:
        """Comment on the watch's issue, naming the green run, and close it."""
        self._api("POST", f"/repos/{self.repo}/issues/{number}/comments", body={"body": comment})
        self._api(
            "PATCH",
            f"/repos/{self.repo}/issues/{number}",
            body={"state": "closed", "state_reason": "completed"},
        )

    def closed_main_issues(self, mark: str, since: dt.datetime) -> list[ClosedIssue]:
        """The issues titled with ``mark`` closed after ``since``, newest first (issue #5827)."""
        stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        path = f"/repos/{self.repo}/issues?state=closed&since={stamp}&sort=updated&per_page=100"
        found: list[ClosedIssue] = []
        for item in self._api_list("GET", path):
            if "pull_request" in item or not item.get("closed_at"):
                continue
            closed = _when(item["closed_at"])
            if closed >= since and str(item.get("title") or "").startswith(mark):
                found.append(ClosedIssue(str(item["number"]), str(item.get("body") or ""), closed))
        return found

    def main_issue_body(self, number: str) -> str:
        """The body of one issue."""
        return str(self._api("GET", f"/repos/{self.repo}/issues/{number}").get("body") or "")

    def reopen_main_issue(self, number: str, *, body: str, comment: str) -> None:
        """Replace the watch issue's body, say why on it, and reopen it."""
        self._api("PATCH", f"/repos/{self.repo}/issues/{number}", body={"state": "open", "body": body})
        self._api("POST", f"/repos/{self.repo}/issues/{number}/comments", body={"body": comment})

    def mark_main_issue_flaky(self, number: str, *, body: str, comment: str) -> None:
        """Replace the open watch issue's body, label it flaky, and say why on it (issue #5950)."""
        issue = f"/repos/{self.repo}/issues/{number}"
        self._api("PATCH", issue, body={"body": body})
        self._api("POST", f"{issue}/labels", body={"labels": ["flaky"]})
        self._api("POST", f"{issue}/comments", body={"body": comment})

    def close_revert_prs(self, *, comment: str) -> list[str]:
        """Comment on every open revert the watch opened, naming the green run, and close it."""
        closed: list[str] = []
        for pr in self._api_list("GET", f"/repos/{self.repo}/pulls?state=open&per_page=100"):
            if not str(pr.get("title") or "").startswith(REVERT_MARK):
                continue
            number = str(pr["number"])
            self._api("POST", f"/repos/{self.repo}/issues/{number}/comments", body={"body": comment})
            self._api("PATCH", f"/repos/{self.repo}/pulls/{number}", body={"state": "closed"})
            closed.append(number)
        return closed

    def open_revert_pr(self, *, merge: Merge, reason: str) -> str:
        """Open GitHub's revert pull request for one merge; return its number."""
        node = str(self._api("GET", f"/repos/{self.repo}/pulls/{merge.number}")["node_id"])
        title = f"{REVERT_MARK}: PR #{merge.number}"
        data = self._graphql(_REVERT, {"id": node, "title": title, "body": reason})
        revert = data.get("data", data).get("revertPullRequest", {}).get("revertPullRequest") or {}
        return str(revert.get("number") or "")
