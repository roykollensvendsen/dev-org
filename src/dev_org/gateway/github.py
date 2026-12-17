"""GitHub adapter: the GitHub App implementation of the board and Git/PR contracts.

Implements ``BoardAdapter`` and ``GitPrAdapter`` against GitHub's REST API,
authenticating as a GitHub App installation (section 10.3): a JWT signed
with the app's private key exchanges for a short-lived installation token.
The gateway holds the token; it is never sent to the agent process or
mounted in the sandbox.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jwt

from dev_org.core.board_states import BoardCard, BoardSnapshot, BoardUnreadableError, BoardWriteError
from dev_org.core.branches import GENERATED_FILES, is_delivery_branch
from dev_org.gateway.github_ci import GitHubCiMixin
from dev_org.gateway.github_sent_back import ConflictReturnMixin
from dev_org.gateway.migration import WORK_V1

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: GitHub's REST API returns dynamically shaped JSON; internally we treat it
#: as Any and shape it into the contract's dict[str, object] at the edge.
JSON = dict[str, Any]

#: GitHub's words when a branch update has nothing to do, lower case.
_ALREADY_UPDATED = ("up to date", "up-to-date", "no new commits on the base branch")
#: Check-run conclusions that mean the run failed and the PR cannot merge on it.
_FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "cancelled", "action_required", "startup_failure"})

#: The subject of the commit a conflict repair pushes after regenerating the
#: machine-written files from main (t-GH-868 AC1). The commit keeps the type
#: and a distinct, imperative subject so the branch's own message table and
#: `dev-org check` accept it; the body states why, for whoever reads the log.
_REGENERATE_COMMIT = "fix: Rewrite the script-generated files from main after a conflict"

#: GitHub lists at most this many files in one comparison; a longer one is
#: treated as unreadable, so no path is dropped from a conflict by mistake.
_COMPARE_FILE_CAP = 300

#: How many rebase steps a conflict repair walks before it gives up.
_REBASE_STEP_LIMIT = 500


def _git_in(folder: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run one git command in a checkout and return the finished process."""
    git = shutil.which("git")
    if git is None:
        msg = "git is not installed"
        raise RuntimeError(msg)
    env = {**os.environ, "GIT_EDITOR": "true"}
    return subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", folder, *args],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=env,
    )


def rebase_taking_main(folder: str, generated: frozenset[str], base: str = "origin/main") -> None:
    """Rebase the checked-out branch onto ``base``, taking main's generated files.

    Each step that stops on a conflict is resolved only when every conflicted
    path is in ``generated``: those take the side already on ``base`` (the
    script rewrites them afterwards). A stop in any other path aborts the
    rebase and raises, so hand-written code is never resolved here (t-GH-868).
    """
    if _git_in(folder, "rebase", base).returncode == 0:
        return
    for _step in range(_REBASE_STEP_LIMIT):
        listed = _git_in(folder, "diff", "--name-only", "--diff-filter=U")
        conflicted = {line.strip() for line in listed.stdout.splitlines() if line.strip()}
        if not conflicted or not conflicted <= generated:
            _git_in(folder, "rebase", "--abort")
            hand = ", ".join(sorted(conflicted - generated)) or "an unreadable step"
            msg = f"the rebase stopped in a file no script writes: {hand}"
            raise RuntimeError(msg)
        for path in sorted(conflicted):
            _git_in(folder, "checkout", "--ours", "--", path)
            _git_in(folder, "add", "--", path)
        if _git_in(folder, "diff", "--cached", "--quiet").returncode == 0:
            done = _git_in(folder, "rebase", "--skip")
        else:
            done = _git_in(folder, "rebase", "--continue")
        if done.returncode == 0:
            return
    _git_in(folder, "rebase", "--abort")
    msg = "the rebase did not finish within its step limit"
    raise RuntimeError(msg)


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


def _card_column(item: dict[str, Any]) -> str:
    """The Status column of one project item, or empty when it has none."""
    for value in (item.get("fieldValues") or {}).get("nodes") or []:
        field = value.get("field") or {}
        if field.get("name") == "Status":
            return str(value.get("name") or "")
    return ""


class GitHubAdapter(GitHubCiMixin, ConflictReturnMixin):
    """Talk to GitHub as the dev-org-app installation."""

    def __init__(  # noqa: PLR0913 - credentials, target and test seam are distinct inputs
        self,
        *,
        app_id: int,
        private_key_path: str | Path,
        repo: str,
        host: str = "api.github.com",
        gh_runner: Callable[[Sequence[str], Mapping[str, str]], tuple[int, str, str]] | None = None,
        project_number: int | None = None,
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
        #: The number of the GitHub project that is dev-org's board. The
        #: project is created by the operator (or, once built, ``init``);
        #: when absent, a board command is a concrete error, never a guess.
        self.project_number = project_number
        #: The project's ids, read once and reused by this adapter's writes.
        self._project: dict[str, Any] | None = None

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

    def installation_token(self) -> str:
        """Exchange the JWT for a short-lived installation access token.

        Public for the loop's own ``gh`` calls (issue #1335). Find this repo's
        installation ID, then POST to the app's access-tokens endpoint.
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
        token = self.installation_token()
        return self._api_authed(method, path, token=token, body=body)

    def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]:
        """Call the GitHub API and require the result to be a JSON list."""
        token = self.installation_token()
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
        body = {key: value for key, value in fields.items() if key in {"state", "labels", "body", "title"}}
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

    def label_names(self) -> list[str]:
        """Every label name the repository has, for the BOARD-R9 table check."""
        labels = self._api_list("GET", f"/repos/{self.repo}/labels?per_page=100")
        return [str(label.get("name") or "") for label in labels]

    def create_label(self, name: str, description: str) -> None:
        """Create one missing label with its description (BOARD-R9).

        Never called for an ``area:`` label: that family is the writer's.
        An existing label is left alone, so its colour and description stay.
        """
        self._api("POST", f"/repos/{self.repo}/labels", body={"name": name, "description": description})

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
        """Take one label off an issue, leaving its other labels alone.

        A label the issue does not carry is already off: GitHub answers that
        with 404 "Label does not exist", and that counts as done, so turning a
        draft ready never stops on a label it never had.
        """
        number = external_id.removeprefix("GH-")
        try:
            self._api_list("DELETE", f"/repos/{self.repo}/issues/{number}/labels/{label}")
        except RuntimeError as error:
            if "404" in str(error) and "Label does not exist" in str(error):
                return
            raise

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """The open delivery PR of an issue, shaped for the split check.

        A delivery branch names its issue -- ``devorg/<n>-<slug>`` in the
        board grammar -- so an open PR's branch is matched on that shape,
        with the number and the trailing dash keeping #1 from matching #16's
        branch. dev-org never recognizes the generation-1
        ``devorg-t-GH-<n>-fix`` form as its own, so it is never matched and
        never touched (GIT-R2).
        """
        number = external_id.removeprefix("GH-")
        for pr in self.list_open_prs():
            branch = str(pr.get("branch") or "")
            if is_delivery_branch(branch) and branch.startswith(f"devorg/{number}-"):
                return {"number": pr.get("number"), "draft": pr.get("draft"), "labels": pr.get("labels")}
        return None

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove the named labels from a pull request, one call each (GIT-R20).

        A pull request is an issue on GitHub, so the issues labels endpoint
        carries the removal; the labels come off together in this one step,
        and each name is deleted alone, never the whole set.
        """
        for label in labels:
            self.remove_issue_label(pr, label)

    # -- ProjectBoard contract (BOARD-R2, BOARD-R17-R22) ---------------------

    def _graphql(self, query: str, variables: dict[str, object] | None = None) -> JSON:
        """POST one GraphQL query as the installation.

        GitHub Projects v2 has no REST surface, so the board is read and
        written here. A GraphQL answer with ``errors`` is a concrete
        failure, never a silently empty board.
        """
        token = self.installation_token()
        req = self._request(
            "POST",
            "/graphql",
            headers={"Authorization": f"Bearer {token}"},
            body={"query": query, "variables": variables or {}},
        )
        answer = self._call(req)
        if answer.get("errors"):
            msg = f"github graphql: {answer['errors']}"
            raise RuntimeError(msg)
        data = answer.get("data")
        return data if isinstance(data, dict) else {}

    _PROJECT_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    projectV2(number: $number) {
      id
      shortDescription
      fields(first: 50) {
        nodes {
          ... on ProjectV2SingleSelectField { id name options { id name } }
          ... on ProjectV2Field { id name }
        }
      }
      items(first: 100) {
        nodes {
          id
          content { ... on Issue { number } }
          fieldValues(first: 20) {
            nodes {
              ... on ProjectV2ItemFieldSingleSelectValue {
                name
                field { ... on ProjectV2SingleSelectField { name } }
              }
              ... on ProjectV2ItemFieldTextValue {
                text
                field { ... on ProjectV2Field { name } }
              }
            }
          }
        }
      }
    }
  }
}
"""

    def _load_project(self) -> dict[str, Any]:
        """Read the project once: its id, fields, options, items and stamp."""
        if self._project is None:
            if self.project_number is None:
                msg = "the project board is not named in the settings"
                raise RuntimeError(msg)
            owner, _, name = self.repo.partition("/")
            data = self._graphql(
                self._PROJECT_QUERY,
                {"owner": owner, "name": name, "number": self.project_number},
            )
            project = ((data.get("repository") or {}).get("projectV2")) or {}
            if not project.get("id"):
                msg = f"no project {self.project_number} on {self.repo}"
                raise RuntimeError(msg)
            self._project = project
        return self._project

    def _fields(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """The ``Status`` and ``Now`` fields of the project."""
        status = now = None
        for field in (self._load_project().get("fields") or {}).get("nodes") or []:
            if field.get("name") == "Status":
                status = field
            elif field.get("name") == "Now":
                now = field
        return status, now

    def _items(self) -> dict[str, dict[str, Any]]:
        """The project's items by issue number."""
        items: dict[str, dict[str, Any]] = {}
        for item in (self._load_project().get("items") or {}).get("nodes") or []:
            number = (item.get("content") or {}).get("number")
            if number is not None:
                items[str(number)] = item
        return items

    def read_board(self) -> BoardSnapshot:
        """The project's columns, cards and short description."""
        try:
            project = self._load_project()
            status, _ = self._fields()
        except RuntimeError as error:
            raise BoardUnreadableError(str(error)) from error
        columns = tuple(option.get("name", "") for option in (status or {}).get("options") or [])
        cards: list[BoardCard] = []
        for number, item in sorted(self._items().items(), key=lambda pair: int(pair[0])):
            column = now = ""
            for value in (item.get("fieldValues") or {}).get("nodes") or []:
                field = value.get("field") or {}
                if field.get("name") == "Status":
                    column = str(value.get("name") or "")
                elif field.get("name") == "Now":
                    now = str(value.get("text") or "")
            cards.append(BoardCard(number=number, column=column, now=now))
        return BoardSnapshot(
            columns=columns,
            cards=tuple(cards),
            short_description=str(project.get("shortDescription") or ""),
        )

    def _write(self, query: str, variables: dict[str, object], what: str) -> None:
        """One board mutation; a failure is a retryable write error."""
        try:
            self._graphql(query, variables)
        except RuntimeError as error:
            msg = f"{what}: {error}"
            raise BoardWriteError(msg) from error
        self._project = None

    def _place(self, item_id: str, column: str, position: int | None) -> None:
        """Set the column, then put the card at the position within it."""
        status, _ = self._fields()
        project_id = self._load_project()["id"]
        if status is None:
            msg = "the board has no Status field"
            raise BoardWriteError(msg)
        option = next(
            (option for option in (status or {}).get("options") or [] if option.get("name") == column),
            None,
        )
        if option is None:
            msg = f"the board has no {column} column"
            raise BoardWriteError(msg)
        self._write(
            """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field,
    value: {singleSelectOptionId: $option}}) { projectV2Item { id } }
}""",
            {"project": project_id, "item": item_id, "field": status["id"], "option": option["id"]},
            f"moving #{item_id} to {column}",
        )
        if position is not None:
            self._reorder(item_id, column, position)

    def _reorder(self, item_id: str, column: str, position: int) -> None:
        """Place one card at a position by naming the card it follows."""
        project_id = self._load_project()["id"]
        items = self._items()
        number = next((n for n, item in items.items() if item["id"] == item_id), None)
        in_column = [n for n in sorted(items, key=int) if n != number and _card_column(items[n]) == column]
        after = None
        if position > 0 and position - 1 < len(in_column):
            after = items[in_column[position - 1]]["id"]
        self._write(
            """
mutation($project: ID!, $item: ID!, $after: ID) {
  updateProjectV2ItemPosition(input: {projectId: $project, itemId: $item, afterId: $after}) {
    clientMutationId } }""",
            {"project": project_id, "item": item_id, "after": after},
            f"placing #{item_id}",
        )

    def _issue_node_id(self, issue: str) -> str:
        """The GraphQL node id of one issue."""
        number = issue.removeprefix("GH-")
        data = self._api("GET", f"/repos/{self.repo}/issues/{number}")
        node = data.get("node_id")
        if not isinstance(node, str):
            msg = f"issue #{number} has no node id"
            raise BoardWriteError(msg)
        return node

    def create_column(self, name: str) -> None:
        """Add one missing ``Status`` value, keeping the existing ones."""
        status, _ = self._fields()
        if status is None:
            msg = "the board has no Status field"
            raise BoardWriteError(msg)
        options = [
            {"name": option["name"], "description": "", "color": "GRAY"}
            for option in status.get("options") or []
        ]
        options.append({"name": name, "description": "", "color": "GRAY"})
        self._write(
            """
mutation($field: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]!) {
  updateProjectV2Field(input: {fieldId: $field, singleSelectOptions: $options}) {
    projectV2Field { ... on ProjectV2SingleSelectField { id } } } }""",
            {"field": status["id"], "options": options},
            f"creating the {name} column",
        )

    def add_card(self, issue: str, column: str, now: str, position: int | None = None) -> None:
        """Add one issue's card, then set its column, Now and place."""
        project_id = self._load_project()["id"]
        content = self._issue_node_id(issue)
        try:
            answer = self._graphql(
                """
mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) { item { id } } }""",
                {"project": project_id, "content": content},
            )
        except RuntimeError as error:
            msg = f"adding #{issue}: {error}"
            raise BoardWriteError(msg) from error
        item_id = (((answer.get("addProjectV2ItemById") or {}).get("item")) or {}).get("id")
        if not item_id:
            msg = f"adding #{issue} returned no item"
            raise BoardWriteError(msg)
        self._project = None
        self._place(item_id, column, position)
        self.set_now(issue, now)

    def remove_card(self, issue: str) -> None:
        """Remove one issue's card from the project."""
        item = self._items().get(issue)
        if item is None:
            return
        project_id = self._load_project()["id"]
        self._write(
            """
mutation($project: ID!, $item: ID!) {
  deleteProjectV2Item(input: {projectId: $project, itemId: $item}) { deletedItemId } }""",
            {"project": project_id, "item": item["id"]},
            f"removing #{issue}",
        )

    def move_card(self, issue: str, column: str, position: int | None = None) -> None:
        """Move one issue's card to a column and position."""
        item = self._items().get(issue)
        if item is None:
            msg = f"#{issue} has no card to move"
            raise BoardWriteError(msg)
        self._place(item["id"], column, position)

    def set_now(self, issue: str, now: str) -> None:
        """Write the ``Now`` text field of one card."""
        item = self._items().get(issue)
        _, field = self._fields()
        if item is None or field is None:
            msg = f"#{issue} has no card or the board has no Now field"
            raise BoardWriteError(msg)
        project_id = self._load_project()["id"]
        self._write(
            """
mutation($project: ID!, $item: ID!, $field: ID!, $text: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field, value: {text: $text}}) {
    projectV2Item { id } } }""",
            {"project": project_id, "item": item["id"], "field": field["id"], "text": now},
            f"writing Now of #{issue}",
        )

    def set_short_description(self, text: str) -> None:
        """Write the project's short description: the stamp (BOARD-R3)."""
        project_id = self._load_project()["id"]
        self._write(
            """
mutation($project: ID!, $text: String!) {
  updateProjectV2(input: {projectId: $project, shortDescription: $text}) {
    projectV2 { id } } }""",
            {"project": project_id, "text": text},
            "writing the stamp",
        )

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
        """Create a branch from base and return its ref, or reuse the existing one.

        dev-org publishes only a branch its own naming made (GIT-R2): a name
        that is not a delivery branch of the GIT-E8 pattern is someone else's
        and is refused rather than touched.
        """
        del commit_message  # part of the contract; the branch ref is the identifier
        if not is_delivery_branch(branch):
            error = f"refusing to publish {branch!r}: it is not a delivery branch (GIT-E8)"
            raise RuntimeError(error)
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

    def pull_request_v1(self, external_id: str) -> dict[str, object] | None:
        """One issue's pull request as ``dev-org.pull-request.v1``, or None.

        A delivery branch names its issue -- ``devorg-t-GH-<n>-fix`` today,
        ``devorg/<n>-...`` in the board grammar -- so the PR is found by
        branch across every state (open, merged, closed). An issue with no
        delivery PR returns None; a field GitHub cannot answer reads null,
        never a guess (GIT-R26), and a state that cannot be read says
        ``unknown``.
        """
        number = external_id.removeprefix("GH-")
        branches = {f"devorg-t-GH-{number}-fix", f"devorg/{number}-fix", f"devorg/{number}-"}
        prs = self._api_list("GET", f"/repos/{self.repo}/pulls?state=all&per_page=100")
        for raw in prs:
            head = raw.get("head") or {}
            if str(head.get("ref") or "") not in branches:
                continue
            return self._shape_pull_request_v1(raw)
        return None

    def _shape_pull_request_v1(self, raw: JSON) -> dict[str, object]:
        """Shape one pull request API row into the show's pull_request object.

        Every field is read with a fallback, so a value GitHub does not give
        -- a missing login, a merge without a time -- is null in the object,
        never invented. ``state`` reports ``merged`` when the PR has a merge
        time, and ``unknown`` when neither a state nor a merge time is
        readable.
        """
        head = raw.get("head") or {}
        user = raw.get("user") or {}
        merged_by = raw.get("merged_by") or {}
        state = str(raw.get("state") or "")
        if not state and not raw.get("merged_at"):
            reported: object = "unknown"
        elif raw.get("merged_at"):
            reported = "merged"
        else:
            reported = state
        return {
            "schema": "dev-org.pull-request.v1",
            "number": raw.get("number") or None,
            "title": raw.get("title") or None,
            "branch": head.get("ref") or None,
            "author": user.get("login") or None,
            "state": reported,
            "draft": raw.get("draft") if raw.get("draft") is not None else None,
            "head_sha": head.get("sha") or None,
            "merged_at": raw.get("merged_at") or None,
            "merged_by": merged_by.get("login") or None,
        }

    # -- MergeAdapter contract (t-GH-266) ------------------------------------

    def list_open_prs(self) -> list[dict[str, object]]:
        """Open PRs shaped for the merge decision; reviews and files are read separately."""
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
                    "updated_at": str(pr.get("updated_at") or ""),
                    "merged": False,
                }
            )
        return shaped

    def request_reviewers(self, *, pr: str, reviewers: list[str]) -> None:
        """Ask reviewers to review the PR again (issue #1333)."""
        self._api("POST", f"/repos/{self.repo}/pulls/{pr}/requested_reviewers", body={"reviewers": reviewers})

    def pr_files(self, *, pr: str) -> list[str]:
        """The paths a PR changes, for the caller's risk classifier."""
        files = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/files?per_page=100")
        return [str(item.get("filename") or "") for item in files]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        """The PR's reviews, shaped, with their line comments (GIT-R28).

        Each review carries its author's login, its state (``APPROVED``,
        ``CHANGES_REQUESTED``, ``COMMENTED``, ...), its text and the line
        comments that review made, so the caller can read what a review
        asked for and who approved. ``status_only`` marks a review that is
        present but neither approves nor requests changes -- evidence of a
        look, not a decision, which is why it never counts as an approval.
        ``state``/``blocking`` keep the merge gate's shape; ``commit_id`` is the head reviewed.
        """
        reviews = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/reviews?per_page=100")
        comments = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/comments?per_page=100")
        shaped: list[dict[str, object]] = []
        for review in reviews:
            state = str(review.get("state") or "").upper()
            author = (review.get("user") or {}).get("login")
            shaped.append(
                {
                    "user": str(author) if author is not None else None,
                    "state": state,
                    "body": str(review.get("body") or ""),
                    "submitted_at": review.get("submitted_at") or None,
                    "commit_id": str(review.get("commit_id") or ""),
                    "blocking": state == "CHANGES_REQUESTED" or bool(review.get("blocking")),
                    "status_only": state in {"COMMENTED", "PENDING", ""},
                    "line_comments": [
                        {
                            "path": str(comment.get("path") or ""),
                            "line": comment.get("line") or comment.get("original_line"),
                            "body": str(comment.get("body") or ""),
                        }
                        for comment in comments
                        if (comment.get("user") or {}).get("login") == author
                    ],
                }
            )
        return shaped

    def approving_reviews(self, *, pr: str) -> tuple[str, ...]:
        """The logins whose review approved the PR, newest first (GIT-R23).

        An approval names a person who looked and said yes; a ``status_only``
        review never does. The merge record uses this to say who approved the
        merge, or reports the merge rested on the checks alone.
        """
        logins: list[str] = []
        seen: set[str] = set()
        for review in self.pr_reviews(pr=pr):
            if str(review.get("state") or "") != "APPROVED":
                continue
            login = review.get("user")
            if login and str(login) not in seen:
                seen.add(str(login))
                logins.append(str(login))
        return tuple(logins)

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
            # A branch that already holds main's commits is updated: GitHub
            # says "There are no new commits on the base branch." (12.12).
            message = str(error).lower()
            return any(words in message for words in _ALREADY_UPDATED)
        return True

    def pr_merged(self, *, pr: str) -> bool:
        """Whether one PR has merged."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        return bool(data.get("merged") or data.get("merged_at"))

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        """The merge commit of a merged PR, or None when it has not merged.

        GitHub's PR object names ``merge_commit_sha`` only once the PR has
        been merged, so the caller can tell a merge (and its commit) from a
        closure without merging itself.
        """
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        if not (data.get("merged") or data.get("merged_at")):
            return None
        return {"merged": True, "merge_commit": str(data.get("merge_commit_sha") or "")}

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        """Whether one PR can still merge, as GitHub sees it.

        ``state`` is the PR's ``mergeable_state`` (``behind``, ``dirty``,
        ``clean``, ``blocked``, ``unstable``, ``unknown``). ``failed_checks`` names the
        required checks whose latest run on the head failed (any, with no protection readable).
        """
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        state = str(data.get("mergeable_state") or "unknown").lower()
        head = data.get("head")
        sha = str(head.get("sha") or "") if isinstance(head, dict) else ""
        failed: list[str] = []
        if sha:
            runs = self._api("GET", f"/repos/{self.repo}/commits/{sha}/check-runs?per_page=100")
            required = self._required_check_names()
            latest: dict[str, dict[str, object]] = {}
            for run in runs.get("check_runs") or []:
                if not isinstance(run, dict):
                    continue
                name = str(run.get("name") or "")
                seen = latest.get(name)
                if seen is None or str(run.get("started_at") or "") > str(seen.get("started_at") or ""):
                    latest[name] = run
            for name, run in sorted(latest.items()):
                if required and name not in required:
                    continue
                if str(run.get("conclusion") or "") in _FAILED_CONCLUSIONS:
                    failed.append(name)
        return {"state": state, "failed_checks": failed}

    def _required_check_names(self) -> frozenset[str]:
        """The required check names on the base branch; empty when unreadable."""
        try:
            data = self._api("GET", f"/repos/{self.repo}/branches/main/protection")
        except RuntimeError:
            return frozenset()
        checks = data.get("required_status_checks")
        if not isinstance(checks, dict):
            return frozenset()
        names = {str(name) for name in checks.get("contexts") or []}
        names |= {
            str(item.get("context") or "") for item in checks.get("checks") or [] if isinstance(item, dict)
        }
        return frozenset(name for name in names if name)

    def pr_work(self, *, pr: str) -> dict[str, object]:
        """The measured work of one pull request: commits and the diff size.

        ``commits`` is the PR's distinct commit count and ``diff`` the size of
        its changes (``files`` changed, ``additions`` and ``deletions``) as
        GitHub reports them on ``GET /pulls/{pr}``. This is the concrete,
        per-delivery measure of work done (t-GH-501): a poll that only
        advances a timestamp adds no commit and no diff, so it never reads as
        work here. Every part that GitHub did not report is ``None`` (unknown,
        never 0), so a reader never mistakes an empty figure for a zero-work
        delivery. Returns the measured record; the caller owns best-effort.
        """
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        commits = data.get("commits")
        diff = {
            "files": data.get("changed_files"),
            "additions": data.get("additions"),
            "deletions": data.get("deletions"),
        }
        return {
            "commits": commits if isinstance(commits, int) and not isinstance(commits, bool) else None,
            "diff": {
                key: value
                for key, value in diff.items()
                if isinstance(value, int) and not isinstance(value, bool)
            },
        }

    def merge_pr(self, *, pr: str, actor: str = "dev-org") -> str:
        """Merge one pull request by rebase, with no merge commit (GIT-R21).

        The command is exactly ``gh pr merge <pr> --rebase --delete-branch``:
        the branch is rebased onto main and the base fast-forwarded, so the
        history stays linear and the merged branch is cleaned up in the same
        step (GIT-R25). The installation token performs the merge, so it is
        dev-org's identity on the record, never a person's login. The
        rebase re-creates the delivery commits, which keeps their author
        (dev-org, GIT-R9) and sets the committer to the merging identity too.
        ``actor`` is the gateway's evidence; the command itself is the same
        whichever service identity runs it. Returns the base head afterwards.
        """
        del actor  # the token is the identity; dev-org merges as itself
        self._run_gh(["pr", "merge", "--rebase", "--delete-branch", pr, "--repo", self.repo])
        return self._base_sha("main")

    def delete_remote_branch(self, branch: str) -> str | None:
        """Delete one branch on the remote, keeping its head first (t-GH-873).

        The rebase merge already deletes its branch when the repository is
        set up for it; this is the explicit fallback for a branch a merge or
        a person left behind, so a finished delivery never leaves dead weight
        on the remote (GIT-R25). The branch's head is kept under a
        ``replaced/`` tag before the delete, and the delete is refused when
        that tag cannot be written, so no branch dev-org deletes is lost for
        good (the owner's first rule). Returns the tag that kept the head, or
        None when the branch was already gone; the caller names it in its trace
        event. A branch that is already gone is left alone.
        """
        kept = self._keep_branch_head(branch, prefix="replaced")
        if kept is None:
            return None  # the branch is already gone; nothing to keep or delete
        try:
            self._run_gh(["api", "--method", "DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}"])
        except RuntimeError as error:
            if "404" in str(error) or "not found" in str(error).lower():
                # the branch disappeared after being kept; the tag still points at it
                return kept
            raise
        return kept

    def _keep_branch_head(self, branch: str, *, prefix: str) -> str | None:
        """Keep a branch's head under a ``prefix/`` tag; refuse to lose it.

        This is the one guard every branch delete and force-push goes through
        (the owner's first rule, t-GH-873): the branch's head is read and kept
        as a lightweight tag on origin under ``prefix/<branch>/<utc>`` *before*
        any destroy, and a destroy a caller means to perform is refused when
        the tag cannot be written. Returns the tag name, or None when the
        branch is already gone (nothing was lost, so nothing is kept). Raises
        when the branch exists but its head cannot be kept, so a caller must
        not go on to destroy it.
        """
        sha = self._branch_head_sha(branch)
        if sha is None:
            return None
        tag = f"{prefix}/{branch}/{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
        self._create_tag_if_absent(tag, sha=sha)
        return tag

    def _branch_head_sha(self, branch: str) -> str | None:
        """The head sha of one branch, or None when the branch does not exist."""
        try:
            data = self._api("GET", f"/repos/{self.repo}/git/ref/heads/{branch}")
        except RuntimeError as error:
            if "404" in str(error) or "not found" in str(error).lower():
                return None
            raise
        obj = data.get("object") or {}
        sha = obj.get("sha")
        return str(sha) if isinstance(sha, str) else None

    def main_head_sha(self) -> str:
        """The current head of main."""
        return self._base_sha("main")

    _PARTIAL_RELEASE_ATTEMPTS = 3  # t-GH-606: bounded retries before the issue is stranded

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Preserve a partial delivery's work and release its issue (BH3, BL5).

        A partial or draft PR is never merged, but it must not leave its own
        issue unpickable. This tags the PR's head on origin under a stable label
        naming the issue and the moment, closes the draft PR, and removes the
        branch's claim on the issue — so the work is preserved on origin and the
        issue is eligible again (its ``has_open_pr`` and ``has_branch`` claims
        fall away). The tag name is returned so the caller logs it. Idempotent:
        a tag that already exists is reused, and a PR already closed is left
        closed. The tag is the durable record; the branch removal is the release.
        """
        if not head_sha:
            head_sha = self._head_sha_of_pr(pr)
        tag = self._partial_tag_name(issue=issue)
        last_error: Exception | None = None
        for attempt in range(1, self._PARTIAL_RELEASE_ATTEMPTS + 1):
            # a transient API error must not strand the issue (t-GH-606)
            try:
                self._create_tag_if_absent(tag, sha=head_sha)
                # Close the draft PR; a closed PR stops counting as the issue's open PR.
                self._api("PATCH", f"/repos/{self.repo}/pulls/{pr}", body={"state": "closed"})
                # Remove the branch claim that also marks the issue held.
                with contextlib.suppress(RuntimeError):
                    self._api("DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}")
            except (
                urllib.error.HTTPError,
                urllib.error.URLError,
                json.JSONDecodeError,
                TimeoutError,
            ) as error:
                last_error = error
                if attempt < self._PARTIAL_RELEASE_ATTEMPTS:
                    time.sleep(attempt * 2)  # short bounded backoff before the next try
            else:
                return tag
        if last_error is not None:
            raise last_error
        return tag  # pragma: no cover - the retried sequence always returns or raises

    def _head_sha_of_pr(self, pr: str) -> str:
        """The current head sha of one PR, read from GitHub."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        head = data.get("head")
        sha = head.get("sha") if isinstance(head, dict) else None
        return str(sha or "")

    @staticmethod
    def _partial_tag_name(*, issue: str) -> str:
        """One stable tag name for a released partial delivery (BH3).

        ``partial/<issue>/<utc>`` names the issue and the release moment so a
        person can tell one release from another and find the preserved work
        again; the seconds-resolution UTC time makes repeated releases of the
        same issue each get their own tag, never overwriting an earlier one.
        """
        moment = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return f"partial/{issue}/{moment}"

    def _create_tag_if_absent(self, tag: str, *, sha: str) -> None:
        """Create a lightweight tag on origin at ``sha`` unless it already exists."""
        try:
            self._api(
                "POST",
                f"/repos/{self.repo}/git/refs",
                body={"ref": f"refs/tags/{tag}", "sha": sha},
            )
        except RuntimeError as exc:
            if "already exists" not in str(exc).lower() and "Reference already exists" not in str(exc):
                raise

    # -- merge-conflict resolution (t-GH-868) -------------------------------

    def pr_conflict(self, *, pr: str) -> dict[str, object] | None:
        """Report the conflicted paths of a dirty PR, split into three views.

        The ``conflicting`` view is every path of the PR's own diff -- the files
        a rebase would replay against main -- which is where a conflict can
        arise; ``generated`` is the subset a script generates and ``removed``
        the subset main no longer carries, so the core's classifier can decide
        the repair (ADR-DEV-011). A PR that is not conflicted (not dirty), or
        whose diff cannot be read, returns None: there is nothing to repair.
        """
        pr_num = str(pr)
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr_num}")
        if (
            data.get("mergeable") is not False
            or "dirty" not in str(data.get("mergeable_state") or "").lower()
        ):
            return None
        try:
            paths = self.pr_files(pr=pr_num)
        except Exception:  # noqa: BLE001 - an unreadable diff is no conflicted paths
            return None
        if not paths:
            return None
        # A conflict can arise only in a file both sides changed since they
        # parted; narrowing to those keeps a code PR whose one clash is in a
        # generated file repairable. An unreadable comparison keeps every path.
        both = self._changed_on_main_since(data, paths)
        if both is not None:
            paths = [path for path in paths if path in both]
            if not paths:
                return None
        main_files = self._main_file_names()
        removed = tuple(path for path in paths if path not in main_files)
        generated = tuple(path for path in paths if path in self._generated_files())
        return {
            "conflicting": tuple(paths),
            "generated": generated,
            "removed": removed,
        }

    def _changed_on_main_since(self, data: JSON, paths: list[str]) -> frozenset[str] | None:
        """The PR's paths main changed since the PR's branch parted from it.

        Read from GitHub's compare view (merge base to main), so no clone is
        needed per pass. None when the comparison cannot be read or is too
        large to list in full, and the caller then keeps every path.
        """
        head = str((data.get("head") or {}).get("sha") or "")
        base_ref = str((data.get("base") or {}).get("ref") or "main")
        if not head:
            return None
        try:
            parted = self._api("GET", f"/repos/{self.repo}/compare/{base_ref}...{head}")
            merge_base = str((parted.get("merge_base_commit") or {}).get("sha") or "")
            if not merge_base:
                return None
            moved = self._api("GET", f"/repos/{self.repo}/compare/{merge_base}...{base_ref}")
        except Exception:  # noqa: BLE001 - an unreadable comparison keeps every path
            return None
        files = moved.get("files")
        if not isinstance(files, list) or len(files) >= _COMPARE_FILE_CAP:
            return None
        changed: set[str] = set()
        for item in files:
            if isinstance(item, dict):
                changed.add(str(item.get("filename") or ""))
                changed.add(str(item.get("previous_filename") or ""))
        return frozenset(path for path in paths if path in changed)

    def _generated_files(self) -> frozenset[str]:
        """The scene's generated-file registry, so the gateway is not its own judge.

        The core owns which files a script generates (``GENERATED_FILES``); the
        gateway reads that decision, never a copy, so the two cannot drift. A
        file a script generates is machine-owned and its conflict is repaired by
        running the script again.
        """
        return frozenset(GENERATED_FILES)

    def _main_file_names(self) -> frozenset[str]:
        """Every path on main's current tree, from the git tree API.

        Whether a conflicted file is code main removed or renamed is decided by
        whether it still exists on main. A tree that cannot be read names no
        files, so ``removed`` reads empty and the classifier falls back to the
        other views rather than guessing about removed code.
        """
        try:
            base = self._base_sha("main")
        except Exception:  # noqa: BLE001 - an unreadable main means no file facts
            return frozenset()
        collected: set[str] = set()
        try:
            tree = self._api("GET", f"/repos/{self.repo}/git/trees/{base}?recursive=1")
            for entry in tree.get("tree") or []:
                path = entry.get("path") if isinstance(entry, dict) else None
                if path and entry.get("type") == "blob":
                    collected.add(str(path))
        except Exception:  # noqa: BLE001 - an unreadable tree means no file facts
            return frozenset()
        return frozenset(collected)

    def close_removed_code_pr(
        self, *, pr: str, branch: str, head_sha: str, issue: str, removed: tuple[str, ...]
    ) -> str:
        """Preserve the head, comment on the removed code, close the PR and release the issue.

        The contract of AC3 of t-GH-868: a PR whose conflict touches code main
        removed or renamed cannot be saved by any hand resolution, so its head is
        preserved under a ``partial/<issue>/<moment>`` tag, the PR is closed
        with a comment naming the removed code, and the issue becomes eligible
        again so the next delivery starts from main. This reuses the partial-release
        path (tag + close + branch removal) and writes the one comment naming the
        removed code in front of it. Returns the tag name.
        """
        if removed:
            body = (
                "dev-org closed this pull request because its change conflicts "
                f"with code main has removed or renamed: {', '.join(removed)}. "
                f"The work is preserved as a tag and issue #{issue} will be "
                "delivered again from main."
            )
            # A comment that cannot be written is one lost part; the release below
            # is what makes the issue deliverable again, so it still runs.
            with contextlib.suppress(Exception):
                self.add_issue_comment(pr, body)
        return self.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)

    def regenerate_conflict_pr(
        self, *, pr: str, branch: str, paths: tuple[str, ...], commands: tuple[str, ...]
    ) -> list[str]:
        """Take main's version of the generated paths, rerun their scripts, push.

        The contract of AC1 of t-GH-868: a conflict that is only in files a
        script generates is repaired by resetting those files to main's content
        and running the producing script again, so the branch's content is the
        machine's, taken from main, never a hand resolution. The work runs in a
        temporary clone of the repository so it never touches the shared checkout;
        the regenerated paths are pushed to origin and returned for the trace. A
        step that cannot complete raises, and the caller records and passes the
        repair over rather than force-resolving hand-written code.
        """
        del pr  # the branch names the PR; the repair pushes to that branch
        remote = self._authed_remote()
        with tempfile.TemporaryDirectory(prefix="dev-org-regenerate-") as folder:
            self._run_git("clone", "--no-checkout", remote, folder)
            self._run_git_in(folder, "fetch", "origin", branch)
            self._run_git_in(folder, "checkout", "-b", branch, f"origin/{branch}")
            # A conflict that is only in generated files is repaired by
            # rebasing onto main, taking main's version of each generated file
            # wherever a step stops, and letting the script regenerate it: the
            # branch's read of those files becomes the machine's, never a hand
            # resolution (t-GH-868 AC1). A stop in any other file aborts.
            rebase_taking_main(folder, frozenset(paths))
            for command in commands:
                self._run_shell_in(folder, command)
            if self._git_dirty_in(folder):
                self._run_git_in(folder, "add", "-A")
                self._run_git_in(folder, "commit", "-m", _REGENERATE_COMMIT)
            self._run_git_in(folder, "push", "--force-with-lease", "origin", branch)
        return list(paths)

    def _authed_remote(self) -> str:
        """The repository's remote URL carrying dev-org's installation identity.

        A plain https URL gains the ``x-access-token`` part dev-org's app token
        authenticates with; a local path or ssh URL (a test's local bare origin)
        is used as it is, because the installation token is only for https.
        """
        if self.repo.startswith("/") or self.repo.startswith("file:") or self.repo.startswith("ssh"):
            return self.repo
        token = self.installation_token()
        return f"https://x-access-token:{token}@github.com/{self.repo}.git"

    @staticmethod
    def _run_git_in(folder: str, *args: str) -> None:
        """Run one git command inside a checked-out clone, on failure raise."""
        GitHubAdapter._run_git("--git-dir", str(Path(folder) / ".git"), "-C", folder, *args)

    @staticmethod
    def _run_git(*args: str) -> None:
        """Run one git command against a clone, on failure raise the message."""
        git = shutil.which("git")
        if git is None:
            msg = "git is not installed"
            raise RuntimeError(msg)
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, *args],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if done.returncode != 0:
            msg = f"git {' '.join(args)} failed: {done.stderr.strip()[-300:]}"
            raise RuntimeError(msg)

    @staticmethod
    def _run_shell_in(folder: str, command: str) -> None:
        """Run one regenerating command inside the clone, on failure raise."""
        done = subprocess.run(  # noqa: S602 - the caller's own regenerating command
            command,
            shell=True,
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if done.returncode != 0:
            msg = f"the regenerating command failed: {done.stderr.strip()[-300:]}"
            raise RuntimeError(msg)

    @staticmethod
    def _git_dirty_in(folder: str) -> bool:
        """Whether the clone's working tree has changes after regeneration."""
        git = shutil.which("git")
        if git is None:
            return False
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", folder, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return bool(done.returncode == 0 and done.stdout.strip())

    def _run_gh(self, args: Sequence[str]) -> str:
        """Run one gh command with a token; return stdout or raise.

        ``GH_TOKEN``/``GITHUB_TOKEN`` from the environment wins (an operator
        shell); otherwise the app's short-lived installation token is used.
        """
        gh = shutil.which("gh")
        if gh is None:
            msg = "gh is not installed"
            raise RuntimeError(msg)
        env = dict(os.environ)
        token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN") or self.installation_token()
        env["GH_TOKEN"] = token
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
