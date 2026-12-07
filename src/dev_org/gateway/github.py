"""GitHub adapter: the GitHub App implementation of the board and Git/PR contracts.

Implements ``BoardAdapter`` and ``GitPrAdapter`` against GitHub's REST API,
authenticating as a GitHub App installation (section 10.3): a JWT signed
with the app's private key exchanges for a short-lived installation token.
The gateway holds the token; it is never sent to the agent process or
mounted in the sandbox.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jwt

from dev_org.gateway.migration import WORK_V1

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: GitHub's REST API returns dynamically shaped JSON; internally we treat it
#: as Any and shape it into the contract's dict[str, object] at the edge.
JSON = dict[str, Any]


def export_work_v1(raw_issues: list[dict[str, Any]]) -> dict[str, Any]:
    """Shape GitHub API issue rows into the dev-org.work.v1 export format.

    A pure helper so the migration's export path is testable without a live
    GitHub call. GitHub-specific fields are preserved as named metadata
    (``milestone``), so an import into a board without them can report loss.
    """
    issues = [
        {
            "external_id": str(issue["number"]),
            "internal_id": None,
            "title": issue.get("title", ""),
            "status": issue.get("state", ""),
            "priority": _priority_from_labels(issue.get("labels") or []),
            "labels": [label.get("name", "") for label in (issue.get("labels") or [])],
            "body": issue.get("body") or "",
            "milestone": (issue.get("milestone") or {}).get("title", ""),
        }
        for issue in raw_issues
    ]
    return {
        "schema": WORK_V1,
        "project_id": "/repos",
        "exported_at": datetime.now(UTC).isoformat(),
        "issues": issues,
    }


def _priority_from_labels(labels: list[dict[str, Any]]) -> str:
    """The ``prio:N`` label as a P-priority, or the default P2 when absent."""
    for label in labels:
        name = str(label.get("name", ""))
        if not name.startswith("prio:"):
            continue
        stripped = name.removeprefix("prio:")
        if stripped.isdigit():
            return f"P{int(stripped)}"
        return "P2"
    return "P2"


class GitHubAdapter:
    """Talk to GitHub as the dev-org-app installation."""

    def __init__(
        self,
        *,
        app_id: int,
        private_key_path: str | Path,
        repo: str,
        host: str = "api.github.com",
        gh_runner: Callable[[Sequence[str], Mapping[str, str]], tuple[int, str, str]] | None = None,
    ) -> None:
        """Bind the adapter to the app credentials and the target repository.

        The private key is read lazily on first use, so constructing the
        adapter does not require the file to exist yet. ``gh_runner`` is an
        injectable ``gh`` command runner for tests; production uses the real
        ``gh`` binary with an installation token.
        """
        self.app_id = app_id
        self.private_key_path = Path(private_key_path)
        self._private_key: str | None = None
        self.repo = repo
        self.host = host
        self._gh_runner = gh_runner

    def _key(self) -> str:
        """Read the private key once and cache it."""
        if self._private_key is None:
            self._private_key = self.private_key_path.read_text()
        return self._private_key

    # -- auth --------------------------------------------------------------

    def make_jwt(self) -> str:
        """A short-lived JWT signed with the app's private key.

        Public so tests and diagnostics can inspect the token format without
        triggering an installation-token exchange.
        """
        now = int(time.time())
        return jwt.encode(
            {"iat": now - 60, "exp": now + 540, "iss": str(self.app_id)},
            self._key(),
            algorithm="RS256",
        )

    def _installation_token(self) -> str:
        """Exchange the JWT for a short-lived installation access token.

        Two steps: find the installation ID for this repo, then POST to the
        app's access-tokens endpoint with that ID.
        """
        install = self._api_authed("GET", f"/repos/{self.repo}/installation", token=self.make_jwt())
        install_id = install["id"]
        if not isinstance(install_id, int):
            msg = "installation endpoint returned no numeric id"
            raise TypeError(msg)
        result = self._api_authed(
            "POST",
            f"/app/installations/{install_id}/access_tokens",
            token=self.make_jwt(),
        )
        token = result["token"]
        if not isinstance(token, str):
            msg = "installation token endpoint returned no token string"
            raise TypeError(msg)
        return token

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        body: JSON | None = None,
        accept: str = "application/vnd.github+json",
    ) -> urllib.request.Request:
        url = f"https://{self.host}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        for key, value in headers.items():
            req.add_header(key, value)
        return req

    def _api_authed(self, method: str, path: str, *, token: str, body: JSON | None = None) -> JSON:
        """Call the GitHub API with an explicit bearer token (JWT or install)."""
        req = self._request(method, path, headers={"Authorization": f"Bearer {token}"}, body=body)
        return self._call(req)

    def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON:
        """Call the GitHub API with an installation token."""
        token = self._installation_token()
        return self._api_authed(method, path, token=token, body=body)

    def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]:
        """Call the GitHub API and require the result to be a JSON list."""
        token = self._installation_token()
        req = self._request(method, path, headers={"Authorization": f"Bearer {token}"}, body=body)
        result = self._call_raw(req)
        if not isinstance(result, list):
            msg = f"expected a JSON list from {path}, got {type(result).__name__}"
            raise TypeError(msg)
        return result

    def _call_raw(self, req: urllib.request.Request) -> Any:
        """Perform the HTTP call and return the decoded JSON of any shape."""
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - host is fixed to api.github.com
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            msg = f"github api {req.get_method()} {req.full_url} -> {exc.code}: {body[:200]}"
            raise RuntimeError(msg) from exc

    def _call(self, req: urllib.request.Request) -> JSON:
        """Perform the HTTP call and require a JSON object result."""
        parsed = self._call_raw(req)
        if not isinstance(parsed, dict):
            msg = f"expected a JSON object from {req.full_url}, got {type(parsed).__name__}"
            raise TypeError(msg)
        return parsed

    # -- BoardAdapter contract (section 4) -----------------------------------

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return open issues as the common work model, without a Git task list."""
        issues = self._api_list("GET", f"/repos/{self.repo}/issues?state=open")
        return [
            {
                "external_id": str(issue["number"]),
                "revision": str(issue.get("updated_at", "")),
                "title": issue.get("title", ""),
                "state": issue.get("state", ""),
                "body": issue.get("body") or "",
            }
            for issue in issues
        ]

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with its dependencies in the common work model.

        The external id may be a bare number ("78") or a prefixed one
        ("GH-78"); the API wants the number alone.
        """
        number = external_id.removeprefix("GH-")
        issue = self._api("GET", f"/repos/{self.repo}/issues/{number}")
        milestone = issue.get("milestone")
        return {
            "external_id": str(issue["number"]),
            "revision": str(issue.get("updated_at", "")),
            "title": issue.get("title", ""),
            "state": issue.get("state", ""),
            "body": issue.get("body") or "",
            "labels": [
                str(label.get("name") or "")
                for label in (issue.get("labels") or [])
                if isinstance(label, dict)
            ],
            "milestone": str(milestone.get("title") or "") if isinstance(milestone, dict) else None,
        }

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update only the owned fields of an issue."""
        body = {key: value for key, value in fields.items() if key in {"state", "labels", "body"}}
        if body:
            number = external_id.removeprefix("GH-")
            self._api("PATCH", f"/repos/{self.repo}/issues/{number}", body=body)

    # -- split surface (t-GH-434): create issues, comment, labels, PRs ------

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and milestone; return its number.

        The issues API takes a milestone's number, not its title, so a named
        milestone is looked up first; a name no milestone carries is a
        concrete error, never a silently milestone-less slice (the milestone
        is part of what a split copies, BOARD-R37).
        """
        payload: JSON = {"title": title, "body": body, "labels": list(labels)}
        if milestone:
            payload["milestone"] = self._milestone_number(milestone)
        issue = self._api("POST", f"/repos/{self.repo}/issues", body=payload)
        return str(issue["number"])

    def _milestone_number(self, title: str) -> int:
        """The number of the milestone with this title, or a concrete error."""
        milestones = self._api_list("GET", f"/repos/{self.repo}/milestones?state=all&per_page=100")
        for milestone in milestones:
            if str(milestone.get("title") or "") == title:
                number = milestone.get("number")
                if isinstance(number, int):
                    return number
        msg = f"milestone {title!r} not found in {self.repo}"
        raise RuntimeError(msg)

    def issue_comments(self, external_id: str) -> list[str]:
        """The issue's comment bodies, oldest first, as a split reads them."""
        number = external_id.removeprefix("GH-")
        comments = self._api_list("GET", f"/repos/{self.repo}/issues/{number}/comments?per_page=100")
        return [str(comment.get("body") or "") for comment in comments]

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue (a PR number comments on the PR)."""
        number = external_id.removeprefix("GH-")
        self._api("POST", f"/repos/{self.repo}/issues/{number}/comments", body={"body": body})

    def set_issue_labels(self, external_id: str, labels: tuple[str, ...]) -> None:
        """Replace an issue's labels with the given set."""
        number = external_id.removeprefix("GH-")
        self._api("PATCH", f"/repos/{self.repo}/issues/{number}", body={"labels": list(labels)})

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue, leaving its other labels alone.

        The comment writer changes exactly the label its occasion owns
        (BOARD-R12, BOARD-R23); replacing the whole set from a read
        could drop a label the operator set in between.
        """
        number = external_id.removeprefix("GH-")
        self._api_list(
            "POST",
            f"/repos/{self.repo}/issues/{number}/labels",
            body={"labels": [label]},
        )

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off an issue, leaving its other labels alone."""
        number = external_id.removeprefix("GH-")
        self._api_list("DELETE", f"/repos/{self.repo}/issues/{number}/labels/{label}")

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """The open delivery PR of an issue, shaped for the split check.

        A delivery branch names its issue -- ``devorg-t-GH-<n>-fix`` today,
        ``devorg/<n>-...`` in the board grammar -- so the open PRs are
        matched on either shape, with the trailing dash keeping #1 from
        matching #16's branch.
        """
        number = external_id.removeprefix("GH-")
        for pr in self.list_open_prs():
            branch = str(pr.get("branch") or "")
            if branch.startswith((f"devorg-t-GH-{number}-", f"devorg/{number}-")):
                return {"number": pr.get("number"), "draft": pr.get("draft"), "labels": pr.get("labels")}
        return None

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft pull request out of draft (a ``finish`` proposal)."""
        self._api("PATCH", f"/repos/{self.repo}/pulls/{pr}", body={"draft": False})

    # -- export (section 4: dev-org.work.v1) -------------------------------

    def export_work_v1(self) -> dict[str, object]:
        """Export every issue in the versioned format, including GitHub fields.

        Reads all issues, not only the open ones, so a project moves whole.
        GitHub-specific fields with no common counterpart (here ``milestone``)
        are carried as named metadata so an import can report them as lost
        rather than drop them silently (A72).
        """
        raw = self._api_list("GET", f"/repos/{self.repo}/issues?state=all&per_page=100")
        return export_work_v1(raw)

    # -- GitPrAdapter contract (section 4) -----------------------------------

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Create a branch from base and return its ref, or reuse the existing one."""
        del commit_message  # part of the contract; the branch ref is the identifier
        try:
            self._api(
                "POST",
                f"/repos/{self.repo}/git/refs",
                body={"ref": f"refs/heads/{branch}", "sha": self._base_sha(base)},
            )
        except RuntimeError as exc:
            if "already exists" in str(exc) or "Reference already exists" in str(exc):
                return branch  # idempotent: the branch is already there
            raise
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR for a branch; a duplicate for the same branch returns the existing PR.

        ``draft`` opens the PR as a draft (GitHub rejects a merge of a draft
        by policy, so a partial delivery or a failed verification cannot be
        promoted by accident, issue #251). ``labels`` are the label names to
        apply once the PR exists; the pulls API cannot carry them at creation,
        so they are added through the issues labels endpoint afterwards.
        """
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        pr = self._api(
            "POST",
            f"/repos/{self.repo}/pulls",
            body={"head": branch, "base": "main", "title": title, "body": body, "draft": draft},
        )
        number = str(pr["number"])
        if labels:
            # The issues/labels endpoint answers with a *list* of the applied
            # labels, not a single object; _api_list is the right reader. Using
            # _api here made every partial (draft) delivery fail after the PR
            # and labels were already applied, and stopped the loop (issue
            # #251 draft mechanism).
            self._api_list(
                "POST",
                f"/repos/{self.repo}/issues/{number}/labels",
                body={"labels": list(labels)},
            )
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """Find the open PR for a branch, or None."""
        prs = self._api_list("GET", f"/repos/{self.repo}/pulls?state=open&head={self._head_ref(branch)}")
        return str(prs[0]["number"]) if prs else None

    # -- MergeAdapter contract (t-GH-266) ------------------------------------

    def list_open_prs(self) -> list[dict[str, object]]:
        """Return open PRs shaped for the merge decision.

        The list endpoint carries draft, labels, author, and the auto-merge
        request; reviews, files, and branch protection are read separately
        by the caller that needs them.
        """
        prs = self._api_list("GET", f"/repos/{self.repo}/pulls?state=open&per_page=100")
        shaped: list[dict[str, object]] = []
        for pr in prs:
            head = pr.get("head")
            user = pr.get("user")
            shaped.append(
                {
                    "number": str(pr.get("number") or ""),
                    "title": str(pr.get("title") or ""),
                    "body": str(pr.get("body") or ""),
                    "branch": str(head.get("ref") or "") if isinstance(head, dict) else "",
                    "author": str(user.get("login") or "") if isinstance(user, dict) else "",
                    "draft": bool(pr.get("draft")),
                    "labels": [
                        str(label.get("name") or "")
                        for label in (pr.get("labels") or [])
                        if isinstance(label, dict)
                    ],
                    "auto_merge_armed": pr.get("auto_merge") is not None,
                    "head_sha": str(head.get("sha") or "") if isinstance(head, dict) else "",
                    "merged": False,
                }
            )
        return shaped

    def pr_files(self, *, pr: str) -> list[str]:
        """The paths a PR changes, for the caller's risk classifier."""
        files = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/files?per_page=100")
        return [str(item.get("filename") or "") for item in files]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        """The PR's reviews, for the caller's review gate."""
        return self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/reviews?per_page=100")

    def branch_protection(self) -> dict[str, object]:
        """Whether the base branch requires checks and strict up-to-date.

        An unreadable protection endpoint is reported as neither, so the
        merge service fails closed rather than assuming a safety net.
        """
        try:
            data = self._api("GET", f"/repos/{self.repo}/branches/main/protection")
        except RuntimeError:
            return {"required_checks": False, "strict": False}
        checks = data.get("required_status_checks")
        if not isinstance(checks, dict):
            return {"required_checks": False, "strict": False}
        contexts = checks.get("contexts")
        named = checks.get("checks")
        has_checks = bool(contexts) or bool(named)
        return {"required_checks": has_checks, "strict": bool(checks.get("strict"))}

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        """Arm GitHub auto-merge for one PR through the gh CLI.

        The command is exactly ``gh pr merge --auto --rebase``: GitHub then
        merges only when the required checks pass on the strict, up-to-date
        head. ``actor`` and ``context`` are the gateway's policy evidence;
        the CLI command itself is the same whichever service identity runs it.
        """
        del actor, context  # the gateway service already enforced them
        self._run_gh(["pr", "merge", "--auto", "--rebase", pr, "--repo", self.repo])

    def disarm_auto_merge(self, *, pr: str) -> None:
        """Turn off auto-merge for one PR through the gh CLI."""
        self._run_gh(["pr", "merge", "--disable-auto", pr, "--repo", self.repo])

    def rebase_pr(self, *, pr: str) -> bool:
        """Ask GitHub to update one PR branch with a rebase.

        Returns False on a conflict or any other refusal, so the caller leaves
        the PR alone instead of force-resolving it (issue 13).
        """
        try:
            self._api(
                "PUT",
                f"/repos/{self.repo}/pulls/{pr}/update-branch",
                body={"update_method": "rebase"},
            )
        except RuntimeError as error:
            message = str(error).lower()
            return "up to date" in message or "up-to-date" in message
        return True

    def pr_merged(self, *, pr: str) -> bool:
        """Whether one PR has merged."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        return bool(data.get("merged") or data.get("merged_at"))

    def main_head_sha(self) -> str:
        """The current head of main."""
        return self._base_sha("main")

    def _run_gh(self, args: Sequence[str]) -> str:
        """Run one gh command under dev-org's own identity; stdout or raise.

        DEL-R26: everything dev-org does on GitHub runs under dev-org's own
        identity, never the operator's login. The command therefore always
        carries the app's short-lived installation token, whatever the
        environment holds: a ``GH_TOKEN``/``GITHUB_TOKEN`` in the environment
        belongs to the operator's own shell, and letting it win would turn a
        dev-org action into an action of the operator.
        """
        gh = shutil.which("gh")
        if gh is None:
            msg = "gh is not installed"
            raise RuntimeError(msg)
        env = dict(os.environ)
        env["GH_TOKEN"] = self._installation_token()
        env.pop("GITHUB_TOKEN", None)
        if self._gh_runner is not None:
            returncode, stdout, stderr = self._gh_runner([gh, *args], env)
        else:
            done = subprocess.run(  # noqa: S603 - gh with our own arguments
                [gh, *args],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
                check=False,
            )
            returncode, stdout, stderr = done.returncode, done.stdout, done.stderr
        if returncode != 0:
            msg = f"gh {' '.join(args)} failed: {stderr.strip()[-300:]}"
            raise RuntimeError(msg)
        return stdout

    # -- helpers ------------------------------------------------------------

    def _base_sha(self, base: str) -> str:
        ref = self._api("GET", f"/repos/{self.repo}/git/ref/heads/{base}")
        sha = ref["object"]["sha"]
        if not isinstance(sha, str):
            msg = "git ref endpoint returned no sha string"
            raise TypeError(msg)
        return sha

    def _head_ref(self, branch: str) -> str:
        owner = self.repo.split("/")[0]
        return f"{owner}:{branch}"
