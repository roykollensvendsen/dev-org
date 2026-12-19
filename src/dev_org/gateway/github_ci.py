"""Read a pull request's failed CI jobs and rerun them, for the GitHub adapter.

The merge pass decides whether a failed required check broke while setting
up the job (an image pull, a runner error) and so deserves one rerun
(``dev_org.core.ci_rerun``, issue #1076). This mixin is the GitHub side of
that contract: it reads each failed job's failed steps, run attempt and log
tail, and asks GitHub Actions to rerun a run's failed jobs. It lives apart
from ``github.py`` so that large file does not grow.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from dev_org.core.ci_handback import failing_tests
from dev_org.gateway import pr_ready
from dev_org.gateway.github_ci_checks import GitHubCiChecksMixin
from dev_org.gateway.github_main_watch import GitHubMainWatchMixin
from dev_org.gateway.github_milestone import GitHubMilestoneMixin
from dev_org.gateway.github_pr_diff import GitHubPrDiffMixin
from dev_org.gateway.pr_shots import GitHubShotsMixin

if TYPE_CHECKING:
    JSON = dict[str, Any]

#: Conclusions that mean a check run failed.
_FAILED = frozenset({"failure", "timed_out", "startup_failure"})

#: How much of the end of a job's log is read; the setup error sits near it.
_LOG_TAIL = 16_000


class GitHubCiMixin(
    GitHubPrDiffMixin, GitHubMilestoneMixin, GitHubMainWatchMixin, GitHubCiChecksMixin, GitHubShotsMixin
):
    """Failed-job reads and reruns, mixed into ``GitHubAdapter``.

    It carries the pull-request diff reads (issue #1260), the milestone
    reads (issue #289), the ready-on-CI check reads (issue #1367) and the
    pictures step (issue #1428) along, so the large adapter file does not grow.
    """

    if TYPE_CHECKING:
        repo: str
        host: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...
        def _graphql(self, query: str, variables: dict[str, object] | None = None) -> JSON: ...
        def installation_token(self) -> str:
            """The app's short-lived installation token."""

        def _required_check_names(self) -> frozenset[str]: ...
        def _request(
            self,
            method: str,
            path: str,
            *,
            headers: dict[str, str],
            body: JSON | None = None,
            accept: str = ...,
        ) -> urllib.request.Request: ...

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        """The failed required jobs on a PR's head, with their steps and log tail."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        head = data.get("head")
        sha = str(head.get("sha") or "") if isinstance(head, dict) else ""
        if not sha:
            return []
        runs = self._api("GET", f"/repos/{self.repo}/commits/{sha}/check-runs?per_page=100&filter=latest")
        required = self._required_check_names()
        jobs: list[dict[str, object]] = []
        for run in runs.get("check_runs") or []:
            if not isinstance(run, dict) or str(run.get("conclusion") or "") not in _FAILED:
                continue
            name = str(run.get("name") or "")
            if required and name not in required:
                continue
            job = self._api("GET", f"/repos/{self.repo}/actions/jobs/{run.get('id')}")
            steps = [step for step in job.get("steps") or [] if isinstance(step, dict)]
            jobs.append(
                {
                    "name": name,
                    "job_id": str(job.get("id") or ""),
                    "run_id": str(job.get("run_id") or ""),
                    "run_attempt": job.get("run_attempt") or 1,
                    "head_sha": sha,
                    "failed_steps": [
                        str(s.get("name") or "") for s in steps if s.get("conclusion") in _FAILED
                    ],
                    "log": self._job_log_tail(str(job.get("id") or "")),
                }
            )
        return jobs

    def checks_in_progress(self, *, pr: str) -> bool:
        """Whether any check run on the PR's head has not finished yet (issue #1350)."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        head = data.get("head")
        sha = str(head.get("sha") or "") if isinstance(head, dict) else ""
        if not sha:
            return False
        runs = self._api("GET", f"/repos/{self.repo}/commits/{sha}/check-runs?per_page=100&filter=latest")
        return any(
            isinstance(run, dict) and str(run.get("status") or "") != "completed"
            for run in runs.get("check_runs") or []
        )

    def mark_pr_draft(self, pr: str) -> None:
        """Turn a ready pull request back into a draft (issue #1350)."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        if data.get("draft"):
            return
        query = (
            "mutation($id: ID!) { convertPullRequestToDraft(input: {pullRequestId: $id})"
            " { clientMutationId } }"
        )
        self._graphql(query, {"id": str(data.get("node_id") or "")})

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft out of draft and confirm GitHub shows it ready (issue #1158)."""
        pr_ready.mark_ready(self._api, self._graphql, f"/repos/{self.repo}/pulls/{pr}")

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace a pull request's body, so a kept draft shows its latest attempt (issue #1117)."""
        self._api("PATCH", f"/repos/{self.repo}/pulls/{pr}", body={"body": body})

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        """Ask GitHub Actions to rerun the failed jobs of one workflow run.

        GitHub answers 201 with an empty body, so the JSON reader is not used.
        """
        self._raw("POST", f"/repos/{self.repo}/actions/runs/{run_id}/rerun-failed-jobs")

    def main_failed_tests(self) -> list[str]:
        """The tests main's latest finished push run failed, read from its failed jobs' logs (issue #1383)."""
        data = self._api(
            "GET", f"/repos/{self.repo}/actions/runs?branch=main&event=push&status=completed&per_page=1"
        )
        runs = [run for run in data.get("workflow_runs") or [] if isinstance(run, dict)]
        if not runs or str(runs[0].get("conclusion") or "") not in _FAILED:
            return []
        jobs = self._api("GET", f"/repos/{self.repo}/actions/runs/{runs[0].get('id')}/jobs?per_page=100")
        tests: list[str] = []
        for job in jobs.get("jobs") or []:
            if isinstance(job, dict) and str(job.get("conclusion") or "") in _FAILED:
                tests.extend(failing_tests(self._job_log_tail(str(job.get("id") or ""))))
        return tests

    def pr_base_commit(self, *, pr: str) -> str:
        """The main commit a pull request's head was built on, its merge base with main (issue #1816)."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        head = data.get("head")
        sha = str(head.get("sha") or "") if isinstance(head, dict) else ""
        if not sha:
            return ""
        compare = self._api("GET", f"/repos/{self.repo}/compare/main...{sha}")
        base = compare.get("merge_base_commit")
        return str(base.get("sha") or "") if isinstance(base, dict) else ""

    def main_failed_tests_on(self, sha: str) -> list[str]:
        """The tests main's finished push run on one commit failed, empty when it passed (issue #1816)."""
        data = self._api(
            "GET", f"/repos/{self.repo}/actions/runs?branch=main&event=push&status=completed&head_sha={sha}"
        )
        tests: list[str] = []
        for run in data.get("workflow_runs") or []:
            if not isinstance(run, dict) or str(run.get("conclusion") or "") not in _FAILED:
                continue
            jobs = self._api("GET", f"/repos/{self.repo}/actions/runs/{run.get('id')}/jobs?per_page=100")
            for job in jobs.get("jobs") or []:
                if isinstance(job, dict) and str(job.get("conclusion") or "") in _FAILED:
                    tests.extend(failing_tests(self._job_log_tail(str(job.get("id") or ""))))
        return tests

    def _job_log_tail(self, job_id: str) -> str:
        """The end of one job's log, or empty when GitHub does not give it."""
        if not job_id:
            return ""
        try:
            return self._raw("GET", f"/repos/{self.repo}/actions/jobs/{job_id}/logs")[-_LOG_TAIL:]
        except urllib.error.URLError, OSError:
            return ""

    def _raw(self, method: str, path: str) -> str:
        """Call the GitHub API and return the plain text of the answer."""
        token = self.installation_token()
        req = self._request(method, path, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.build_opener().open(req, timeout=30) as resp:
            return str(resp.read().decode(errors="replace"))
