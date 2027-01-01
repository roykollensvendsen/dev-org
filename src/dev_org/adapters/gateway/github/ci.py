"""Read a pull request's failed CI jobs and rerun them, for the GitHub adapter.

The merge pass decides whether a failed required check broke while setting
up the job (an image pull, a runner error) and so deserves one rerun
(``dev_org.core.merge.ci.ci_rerun``, issue #1076). This mixin is the GitHub side of
that contract: it reads each failed job's failed steps, run attempt and log
tail, and asks GitHub Actions to rerun a run's failed jobs. It lives apart
from ``github.py`` so that large file does not grow.
"""

from __future__ import annotations

import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import IO, TYPE_CHECKING, Any, TypeGuard, override

from dev_org.adapters.gateway import pr_ready
from dev_org.adapters.gateway.github.ci_checks import GitHubCiChecksMixin
from dev_org.adapters.gateway.github.main_watch import GitHubMainWatchMixin
from dev_org.adapters.gateway.github.milestone import GitHubMilestoneMixin
from dev_org.adapters.gateway.github.plan_change import GitHubPlanChangeMixin
from dev_org.adapters.gateway.github.pr_diff import GitHubPrDiffMixin
from dev_org.adapters.gateway.github.shapes import latest_runs
from dev_org.adapters.gateway.pr_shots import GitHubShotsMixin

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from http.client import HTTPMessage

    JSON = dict[str, Any]

_LOGGER = logging.getLogger(__name__)

#: Conclusions that mean a check run failed.
_FAILED = frozenset({"failure", "timed_out", "startup_failure"})

#: How much of the end of a job's log is read; the setup error sits near it.
_LOG_TAIL = 16_000

#: A pytest summary line naming one failed test, read here as plain text so
#: the gateway needs nothing from the core (issue #2019).
_FAILED_TEST = re.compile(r"(?:^|\s)(?:FAILED|ERROR) (\S+::\S+)")
_COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
#: The secret scan's line naming one finding by commit, file, rule and line, after GitHub's timestamp.
_FINDING = re.compile(r"^(?:\S+Z )?Fingerprint:\s+([0-9a-f]{40}:.+:[^:\s]+:\d+)\s*$")


def failed_test_names(logs: Iterable[str]) -> set[str]:
    """The pytest test ids the job logs name as failed (issue #2019)."""
    names: set[str] = set()
    for log in logs:
        for line in _COLOUR.sub("", log).splitlines():
            match = _FAILED_TEST.search(line)
            if match:
                names.add(match.group(1))
    return names


def leak_findings(log: str) -> set[str]:
    """The secret scan's findings one job log names, each as commit, file, rule and line (issue #5680)."""
    matches = (_FINDING.match(line) for line in _COLOUR.sub("", log).splitlines())
    return {match.group(1) for match in matches if match}


def named_failures(logs: Iterable[str]) -> set[str]:
    """The failed tests and leak findings the logs of a PR's failed jobs name (issue #5680).

    CI's gate names no test beside the test group that does, so a silent job
    is allowed when a test is named. With findings alone, every job must name
    one: a failed lint job beside the scan is the pull request's own.
    """
    logs = list(logs)
    tests = failed_test_names(logs)
    findings = [leak_findings(log) for log in logs]
    if not tests and not all(findings):
        return set()
    return tests.union(*findings)


def _names_failure(line: str) -> bool:
    """Whether a log line names a failed test or a leak finding."""
    return bool(_FAILED_TEST.search(line) or _FINDING.match(line))


def brief_log(log: str) -> str:
    """A job log's tail, led by the lines naming a failure from anywhere in it (issue #4195).

    The post-run steps after the pytest summary can push its ``FAILED``
    lines out of the tail, so the whole log is searched for them first, the
    line the tail starts inside included (issue #5680).
    """
    if len(log) <= _LOG_TAIL:
        return log
    tail = log[-_LOG_TAIL:]
    head = log[:-_LOG_TAIL] + tail.partition("\n")[0]
    named = [line for line in _COLOUR.sub("", head).splitlines() if _names_failure(line)]
    return "\n".join([*named, tail])


def failures_were_mains(pr_failed: set[str], main_failed: set[str]) -> bool:
    """Whether a PR named failing tests and every one of them also failed on main (issue #2019)."""
    return bool(pr_failed) and pr_failed <= main_failed


def covering_runs(pr_failed: set[str], runs: Iterable[tuple[str, set[str]]]) -> str:
    """The main runs, comma-joined, whose failures together cover every PR failure, or empty (issue #3659)."""
    if not pr_failed:
        return ""
    seen: set[str] = set()
    ids: list[str] = []
    for run_id, tests in runs:
        mine = tests & (pr_failed - seen)
        if mine:
            ids.append(run_id)
            seen |= mine
        if seen >= pr_failed:
            break  # an older run can add nothing, and each one costs a log read
    return ",".join(ids) if seen >= pr_failed else ""


def runs_since(recent: list[JSON], sha: str) -> list[JSON]:
    """Main's runs, newest first, down to the first one on ``sha`` (issue #3659)."""
    since: list[JSON] = []
    for run in recent:
        if str(run.get("head_sha") or "") == sha:
            break
        since.append(run)
    return since


def _failed(item: object) -> TypeGuard[JSON]:
    """Whether a run or job GitHub returned is one that failed."""
    return isinstance(item, dict) and str(item.get("conclusion") or "") in _FAILED


def _head_sha(pr: JSON) -> str:
    """The commit at the head of a pull request GitHub returned, or empty."""
    head = pr.get("head")
    return str(head.get("sha") or "") if isinstance(head, dict) else ""


def _counts_as_failed(run: object, required: frozenset[str]) -> bool:
    """Whether a check run failed and is required; with no required set, every failed run counts."""
    if not _failed(run):
        return False
    return not required or str(run.get("name") or "") in required


def _unrequired_failures(runs: list[JSON], required_failures: list[JSON]) -> list[JSON]:
    """The failed check runs no rule requires, such as the test groups behind CI's gate (issue #3483)."""
    return [run for run in runs if _failed(run) and run not in required_failures]


class _NoAuthAcrossHosts(urllib.request.HTTPRedirectHandler):
    """Follow a redirect, but never carry the GitHub token to another host (issue #4195).

    A job log answers with a redirect to blob storage, which refuses a
    request that brings a bearer token along; urllib would forward it.
    """

    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and _host(newurl) != _host(req.full_url):
            new.remove_header("Authorization")
        return new


def _host(url: str) -> str:
    """The host and port of a URL."""
    return urllib.parse.urlsplit(url).netloc


def _failed_step_names(job: JSON) -> list[str]:
    """The names of the steps that failed in one job GitHub returned."""
    steps = [step for step in job.get("steps") or [] if isinstance(step, dict)]
    return [str(step.get("name") or "") for step in steps if step.get("conclusion") in _FAILED]


class GitHubCiMixin(
    GitHubPrDiffMixin,
    GitHubMilestoneMixin,
    GitHubMainWatchMixin,
    GitHubCiChecksMixin,
    GitHubShotsMixin,
    GitHubPlanChangeMixin,
):
    """Failed-job reads and reruns, mixed into ``GitHubAdapter``.

    It carries the pull-request diff reads (issue #1260), the milestone
    reads (issue #289), the ready-on-CI check reads (issue #1367), the
    pictures step (issue #1428) and the read of a check plan main changed
    (issue #6121) along, so the large adapter file does not grow.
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
        sha = _head_sha(self._api("GET", f"/repos/{self.repo}/pulls/{pr}"))
        if not sha:
            return []
        runs = self._api("GET", f"/repos/{self.repo}/commits/{sha}/check-runs?per_page=100&filter=latest")
        required = self._required_check_names()
        failed = [run for run in runs.get("check_runs") or [] if _counts_as_failed(run, required)]
        groups = _unrequired_failures(runs.get("check_runs") or [], failed)
        return [self._failed_job(run, sha) for run in failed] + [self._group_job(run, sha) for run in groups]

    def cancelled_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        """The required jobs on a PR's head whose newest run was cancelled (issue #4597).

        As in ``pr_merge_status``, every check counts when no required name can be read.
        """
        sha = _head_sha(self._api("GET", f"/repos/{self.repo}/pulls/{pr}"))
        if not sha:
            return []
        answer = self._api("GET", f"/repos/{self.repo}/commits/{sha}/check-runs?per_page=100&filter=latest")
        required = self._required_check_names()
        return [
            self._job_facts(run, sha)
            for name, run in sorted(latest_runs(answer).items())
            if run.get("conclusion") == "cancelled" and (not required or name in required)
        ]

    def _group_job(self, run: JSON, sha: str) -> dict[str, object]:
        """A failed job no rule requires, with its whole log: a test group behind CI's gate (issue #3483)."""
        job, log = self._job_and_log(run, sha)
        return {**job, "required": False, "log": log}

    def _failed_job(self, run: JSON, sha: str) -> dict[str, object]:
        """One failed check run's job, with its failed steps and log tail led by its failed tests."""
        job, log = self._job_and_log(run, sha)
        return {**job, "log": brief_log(log)}

    def _job_and_log(self, run: JSON, sha: str) -> tuple[dict[str, object], str]:
        """One failed check run's job fields, and its whole log, read once."""
        job = self._job_facts(run, sha)
        return job, self._job_log(str(job["job_id"]))

    def _job_facts(self, run: JSON, sha: str) -> dict[str, object]:
        """One check run's job: its name, run, attempt, head and failed steps."""
        job = self._api("GET", f"/repos/{self.repo}/actions/jobs/{run.get('id')}")
        return {
            "name": str(run.get("name") or ""),
            "job_id": str(job.get("id") or ""),
            "run_id": str(job.get("run_id") or ""),
            "run_attempt": job.get("run_attempt") or 1,
            "head_sha": sha,
            "failed_steps": _failed_step_names(job),
        }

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

    def rerun_whole_run(self, *, run_id: str) -> None:
        """Ask GitHub Actions to rerun every job of one workflow run, the cancelled ones too.

        GitHub documents ``rerun-failed-jobs`` for failed jobs only (issue #4597).
        """
        self._raw("POST", f"/repos/{self.repo}/actions/runs/{run_id}/rerun")

    def main_failed_logs(self) -> list[str]:
        """The log tails of the failed jobs in main's latest finished push run (issues #1383, #1895).

        The test names in them are read by the core (``job_log.failed_tests_in``).
        """
        data = self._api(
            "GET", f"/repos/{self.repo}/actions/runs?branch=main&event=push&status=completed&per_page=1"
        )
        runs = [run for run in data.get("workflow_runs") or [] if isinstance(run, dict)]
        latest = runs[0] if runs else None
        if not _failed(latest):
            return []
        return self._failed_run_logs(latest.get("id"))

    def red_only_from_main(self, *, pr: str) -> bool:
        """Whether every failing test and leak finding of a PR's last checks was also main's (issue #2019)."""
        return bool(self.matching_main_run(pr=pr))

    def matching_main_run(self, *, pr: str) -> str:
        """The main runs whose failures cover every failure a PR names, comma-joined, or empty.

        The PR's failures are read from its head's failed jobs; main's from
        the finished push runs on the PR's base commit and every push run on
        main since (issue #3659), so a PR tested on a red main still counts
        as main's once main is green. A failure is a failed test or a finding of
        the secret scan (issue #5680). A PR whose failed jobs name neither (a
        lint job, a setup error) is never main's.
        """
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        base = data.get("base")
        base_sha = str(base.get("sha") or "") if isinstance(base, dict) else ""
        if not base_sha:
            return ""
        pr_failed = named_failures(str(job.get("log") or "") for job in self.failed_check_jobs(pr=pr))
        if not pr_failed:
            return ""
        return covering_runs(pr_failed, self._main_failures_since(base_sha))

    def waits_for_main_scan(self, *, pr: str) -> bool:
        """Whether a PR's red names a leak finding while main's newest secret scan still fails (issue #5680).

        Bringing the PR up to date before main passes would only fail the scan again.
        """
        jobs = self.failed_check_jobs(pr=pr)
        scans = {str(job["run_id"]) for job in jobs if leak_findings(str(job.get("log") or ""))}
        return any(not self._main_passes_workflow_of(run_id) for run_id in scans)

    def _main_passes_workflow_of(self, run_id: str) -> bool:
        """Whether main's newest push run with a verdict, of the workflow ``run_id`` ran, passed."""
        workflow = self._api("GET", f"/repos/{self.repo}/actions/runs/{run_id}").get("workflow_id")
        data = self._api(
            "GET",
            f"/repos/{self.repo}/actions/workflows/{workflow}/runs"
            "?branch=main&event=push&status=completed&per_page=20",
        )
        runs = [run for run in data.get("workflow_runs") or [] if isinstance(run, dict)]
        verdicts = (run for run in runs if _failed(run) or run.get("conclusion") == "success")
        return next(verdicts, {}).get("conclusion") == "success"

    def _main_failures_since(self, sha: str) -> Iterator[tuple[str, set[str]]]:
        """Each failed main push run on ``sha`` or after it, with the tests and leak findings it names."""
        runs = [*self._main_runs("&head_sha=" + sha), *runs_since(self._main_runs("&per_page=30"), sha)]
        for run in filter(_failed, runs):
            logs = self.main_run_logs(str(run.get("id")))
            yield str(run.get("id")), failed_test_names(logs).union(*map(leak_findings, logs))

    def _main_runs(self, query: str) -> list[JSON]:
        """Main's finished push runs, newest first, narrowed by ``query``."""
        if "per_page" not in query:
            query += "&per_page=20"
        data = self._api(
            "GET", f"/repos/{self.repo}/actions/runs?branch=main&event=push&status=completed{query}"
        )
        return [run for run in data.get("workflow_runs") or [] if isinstance(run, dict)]

    def _failed_run_logs(self, run_id: object) -> list[str]:
        """The log tails of the failed jobs in one workflow run."""
        jobs = self._api("GET", f"/repos/{self.repo}/actions/runs/{run_id}/jobs?per_page=100")
        failed_jobs = [job for job in jobs.get("jobs") or [] if _failed(job)]
        return [self._job_log_tail(str(job.get("id") or "")) for job in failed_jobs]

    def main_run_logs(self, run_id: str) -> list[str]:
        """The whole logs of the failed jobs in one run on main (issue #3348).

        Not the tail: the services' own output after the tests can push the
        line naming the failed test out of it.
        """
        jobs = self._api("GET", f"/repos/{self.repo}/actions/runs/{run_id}/jobs?per_page=100")
        return [self._job_log(str(job.get("id") or "")) for job in jobs.get("jobs") or [] if _failed(job)]

    def _job_log_tail(self, job_id: str) -> str:
        """The end of one job's log, or empty when GitHub does not give it."""
        return self._job_log(job_id)[-_LOG_TAIL:]

    def _job_log(self, job_id: str) -> str:
        """One job's whole log, or empty when GitHub does not give it; a refusal is logged (issue #4195)."""
        if not job_id:
            return ""
        try:
            return self._raw("GET", f"/repos/{self.repo}/actions/jobs/{job_id}/logs")
        except (urllib.error.URLError, OSError) as exc:
            _LOGGER.warning("ci.log_unavailable job=%s status=%s: %s", job_id, getattr(exc, "code", ""), exc)
            return ""

    def _raw(self, method: str, path: str) -> str:
        """Call the GitHub API and return the plain text of the answer."""
        token = self.installation_token()
        req = self._request(method, path, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.build_opener(_NoAuthAcrossHosts()).open(req, timeout=30) as resp:
            return str(resp.read().decode(errors="replace"))
