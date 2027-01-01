"""GitHub adapter: the GitHub App implementation of the board and Git/PR contracts.

Implements ``BoardAdapter`` and ``GitPrAdapter`` against GitHub's REST API,
authenticating as a GitHub App installation (section 10.3). The token, REST,
GraphQL, git and gh calls live in ``client.py`` (``GitHubClient``); the pull
request actions in ``pulls.py`` and the conflict actions in ``conflicts.py``.
This package re-exports every name callers used from the old single file.
"""

from __future__ import annotations

import urllib.parse
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.github.already_on_main import GitHubAlreadyOnMainMixin
from dev_org.adapters.gateway.github.backlog_copy import GitHubBacklogCopyMixin
from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.adapters.gateway.github.client import JSON, GitHubClient, rebase_taking_main
from dev_org.adapters.gateway.github.conflicts import GitHubConflictsMixin
from dev_org.adapters.gateway.github.issue_history import GitHubIssueHistoryMixin
from dev_org.adapters.gateway.github.pulls import GitHubPullsMixin
from dev_org.adapters.gateway.github.rework_comments import GitHubReworkCommentsMixin
from dev_org.adapters.gateway.github_sent_back import ConflictReturnMixin
from dev_org.adapters.gateway.migration import WORK_V1
from dev_org.model.board.board_states import BoardCard, BoardSnapshot, BoardUnreadableError, BoardWriteError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

#: The names callers import from this package; the client's calls live in ``client.py``.
__all__ = ["JSON", "GitHubAdapter", "GitHubClient", "export_work_v1", "rebase_taking_main"]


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


def _column_names(status: dict[str, Any] | None) -> tuple[str, ...]:
    """The board's columns: the options of its Status field, in order."""
    return tuple(option.get("name", "") for option in (status or {}).get("options") or [])


def _card_now(item: dict[str, Any]) -> str:
    """The Now line of one project item, or empty when it has none."""
    for value in (item.get("fieldValues") or {}).get("nodes") or []:
        field = value.get("field") or {}
        if field.get("name") == "Now":
            return str(value.get("text") or "")
    return ""


def _board_card(number: str, item: dict[str, Any]) -> BoardCard:
    """One project item as a board card: its column and its Now line."""
    return BoardCard(number=number, column=_card_column(item), now=_card_now(item))


class GitHubAdapter(
    GitHubCiMixin,
    ConflictReturnMixin,
    GitHubConflictsMixin,
    GitHubAlreadyOnMainMixin,
    GitHubPullsMixin,
    GitHubReworkCommentsMixin,
    GitHubBacklogCopyMixin,
    GitHubIssueHistoryMixin,
    GitHubClient,
):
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
        """Bind the adapter to the app credentials, the repository and its board.

        The credentials and the ``gh_runner`` test seam belong to the client
        (``client.py``); the project number is the board's own.
        """
        GitHubClient.__init__(
            self, app_id=app_id, private_key_path=private_key_path, repo=repo, host=host, gh_runner=gh_runner
        )
        #: The number of the GitHub project that is dev-org's board. The
        #: project is created by the operator (or, once built, ``init``);
        #: when absent, a board command is a concrete error, never a guess.
        self.project_number = project_number
        #: The project's ids, read once and reused by this adapter's writes.
        self._project: dict[str, Any] | None = None

    # -- BoardAdapter contract (section 4) -----------------------------------

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return every open issue as the common work model, without a Git task list."""
        issues = self._api_pages(f"/repos/{self.repo}/issues?state=open")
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

    def read_issue_raw(self, number: int) -> dict[str, Any]:
        """GitHub's own answer for one issue number, which says whether it is a pull request (issue #3720)."""
        return self._api("GET", f"/repos/{self.repo}/issues/{number}")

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
        """Every comment body of the issue, oldest first, as a split reads them."""
        number = external_id.removeprefix("GH-")
        comments = self._api_pages(f"/repos/{self.repo}/issues/{number}/comments")
        return [str(comment.get("body") or "") for comment in comments]

    def issue_comments_authored(self, external_id: str) -> list[dict[str, object]]:
        """Every comment of the issue with its author's login, oldest first (BOARD-R12)."""
        number = external_id.removeprefix("GH-")
        comments = self._api_pages(f"/repos/{self.repo}/issues/{number}/comments")
        return [
            {
                "author": str((comment.get("user") or {}).get("login") or ""),
                "body": str(comment.get("body") or ""),
            }
            for comment in comments
        ]

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        """The open issues (never pull requests) that carry one label: number, title and labels."""
        query = urllib.parse.urlencode({"state": "open", "labels": label})
        issues = self._api_pages(f"/repos/{self.repo}/issues?{query}")
        return [
            {
                "number": str(issue["number"]),
                "title": str(issue.get("title") or ""),
                "labels": [str(label.get("name") or "") for label in issue.get("labels") or []],
            }
            for issue in issues
            if "pull_request" not in issue
        ]

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        """The issues (never pull requests) with one label closed since then (issue #4481).

        GitHub's own ``since`` asks for a change, not a closing, so an issue
        closed earlier and touched later is left out here.
        """
        query = urllib.parse.urlencode({"state": "closed", "labels": label, "since": since.isoformat()})
        return [
            {
                "number": str(issue["number"]),
                "title": str(issue.get("title") or ""),
                "body": str(issue.get("body") or ""),
                "closed_at": str(issue["closed_at"]),
                "state_reason": str(issue.get("state_reason") or ""),
            }
            for issue in self._api_pages(f"/repos/{self.repo}/issues?{query}")
            if "pull_request" not in issue and datetime.fromisoformat(issue["closed_at"]) >= since
        ]

    def closing_pulls(self, external_id: str) -> list[str]:
        """The merged pull requests that closed the issue, each as ``PR #n: title`` (issue #4481)."""
        owner, _, name = self.repo.partition("/")
        number = int(external_id.removeprefix("GH-"))
        data = self._graphql(self._CLOSING_PULLS_QUERY, {"owner": owner, "name": name, "number": number})
        issue = (data.get("repository") or {}).get("issue") or {}
        pulls = (issue.get("closedByPullRequestsReferences") or {}).get("nodes") or []
        return [f"PR #{pull['number']}: {pull['title']}" for pull in pulls if pull.get("merged")]

    _CLOSING_PULLS_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      closedByPullRequestsReferences(first: 50, includeClosedPrs: true) {
        nodes { number title merged }
      }
    }
  }
}
"""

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

    # -- ProjectBoard contract (BOARD-R2, BOARD-R17-R22) ---------------------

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
        items = sorted(self._items().items(), key=lambda pair: int(pair[0]))
        return BoardSnapshot(
            columns=_column_names(status),
            cards=tuple(_board_card(number, item) for number, item in items),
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
