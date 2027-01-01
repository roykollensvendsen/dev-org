"""A look that picks an issue leaves what is the owner's alone (BOARD-R38, issue #5639).

Epics, the ``type:``, ``prio:`` and ``area:`` labels and the milestones are the
owner's to set, and dev-org deletes nothing on the board. The proof runs one
look of ``dev-org work --loop`` over the made-up GitHub of
``test_board_forbidden_writes.py``, whose own look has nothing to pick. Here a
ready issue waits beside the epics, and the look must pick it.

Every call the look sends is written down with what it holds: the ``gh``
commands, the REST calls and the GraphQL calls. Each is read as the changes it
makes on the board, and a forbidden change fails the test with the call's name.
The delivery itself is replaced by one that only records what was picked.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from itertools import pairwise
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import pytest
from tests.test_board_forbidden_writes import BOARD, BODY, EPICS, REPO, SLICE, GitHub, github

from dev_org import cli
from dev_org.adapters.gateway.github.client import GitHubClient
from dev_org.entries.commands import work
from dev_org.foundation.support import gh_token
from dev_org.service.delivery import delivery_wiring

if TYPE_CHECKING:
    import subprocess
    import urllib.request
    from collections.abc import Iterable, Mapping, Sequence

__all__ = ["github"]

#: The labels only the owner sets, by how they start.
OWNER_LABELS = ("type:", "prio:", "area:")

#: A label the call names only by GitHub's own id, so it may be one of the owner's.
UNREAD = "a label named by its id"

#: The options of ``gh issue edit`` that change something the owner decides.
EDIT_OPTIONS = {
    "--add-label": "label",
    "--remove-label": "label",
    "--title": "title",
    "-t": "title",
    "--milestone": "milestone",
    "-m": "milestone",
    "--remove-milestone": "milestone",
}

#: The options of ``gh api`` that hold a field to send, and those that name the method.
FIELD_OPTIONS = ("-f", "-F", "--field", "--raw-field")
METHOD_OPTIONS = ("-X", "--method")

#: What each GraphQL mutation changes. ``updateIssue`` can set any field, so it counts as the
#: milestone, which is forbidden on every issue.
MUTATIONS = {
    "closeIssue": "state",
    "reopenIssue": "state",
    "updateIssue": "milestone",
    "addLabelsToLabelable": "label",
    "removeLabelsFromLabelable": "label",
    "clearLabelsFromLabelable": "label",
    "deleteIssue": "deletion",
    "deleteIssueComment": "deletion",
    "deleteLabel": "deletion",
}


@dataclass(frozen=True)
class Call:
    """One call as it was sent: a ``gh`` command, or a method with its path and fields."""

    gh: tuple[str, ...] = ()
    method: str = ""
    path: str = ""
    sent: Mapping[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        """The call's name in a failure."""
        return " ".join(["gh", *self.gh]) if self.gh else f"{self.method} {self.path} {json.dumps(self.sent)}"


@dataclass(frozen=True)
class Change:
    """One thing a call changes on the board: on which issue, what, and for a label its name."""

    issue: str
    what: str
    label: str = ""


def _options(args: Sequence[str]) -> list[tuple[str, str]]:
    """Each word of a command with the word after it, ``--option=value`` taken apart."""
    words = [part for arg in args for part in (arg.split("=", 1) if arg.startswith("--") else [arg])]
    return list(pairwise([*words, ""]))


def _edits(args: Sequence[str]) -> list[Change]:
    """What ``gh issue edit`` changes on each issue it names."""
    numbers = [arg for arg in args if arg.isdigit()]
    found = [(EDIT_OPTIONS[option], value) for option, value in _options(args) if option in EDIT_OPTIONS]
    return [
        Change(number, what, name) for number in numbers for what, value in found for name in value.split(",")
    ]


def _api_call(args: Sequence[str]) -> Call:
    """The REST or GraphQL call that ``gh api`` sends."""
    sent: dict[str, list[str]] = {}
    options = _options(args)
    for key, _, value in (value.partition("=") for option, value in options if option in FIELD_OPTIONS):
        sent.setdefault(key.removesuffix("[]"), []).append(value)
    methods = [value for option, value in options if option in METHOD_OPTIONS]
    path = next((arg for arg in args if arg == "graphql" or "/" in arg), "")
    return Call(method=(methods or ["POST" if sent else "GET"])[0], path=f"/{path.lstrip('/')}", sent=sent)


def _gh_changes(args: tuple[str, ...], board: Mapping[str, Sequence[str]]) -> list[Change]:
    """What one ``gh`` command changes."""
    match args:
        case ("api", *rest):
            return changes(_api_call(rest), board)
        case ("issue", "close" | "reopen", *rest):
            return [Change(arg, "state") for arg in rest if arg.isdigit()]
        case ("issue", "edit", *rest):
            return _edits(rest)
        case ("issue" | "label", "delete", *_):
            return [Change("", "deletion")]
        case ("issue", "comment", *rest) if "--delete-last" in rest:
            return [Change("", "deletion")]
        case _:
            return []


def _graphql_changes(call: Call) -> list[Change]:
    """What one GraphQL call changes; the made-up GitHub's ids end in the issue's number."""
    told = json.dumps(call.sent)
    issues = re.findall(r"NODE_(\d+)", told) or [""]
    found = [what for name, what in MUTATIONS.items() if re.search(rf"\b{name}\b", told)]
    return [Change(issue, what, UNREAD) for what in found for issue in issues]


def _replaced(issue: str, labels: Iterable[str], board: Mapping[str, Sequence[str]]) -> list[Change]:
    """The labels an issue gains or loses when a call replaces them all."""
    return [Change(issue, "label", name) for name in sorted(set(labels) ^ set(board.get(issue, ())))]


def _patched(issue: str, sent: Mapping[str, Any], board: Mapping[str, Sequence[str]]) -> list[Change]:
    """What a PATCH of one issue changes."""
    found = [Change(issue, what) for what in ("state", "title", "milestone") if what in sent]
    return found + (_replaced(issue, sent["labels"], board) if "labels" in sent else [])


def _rest_changes(call: Call, board: Mapping[str, Sequence[str]]) -> list[Change]:
    """What one REST call changes, by its path below the repository."""
    match (call.method, *call.path.partition("/repos/")[2].split("/")[2:]):
        case ("DELETE", "issues", issue, "labels", label):
            return [Change(issue, "label", unquote(label))]
        case ("PUT" | "DELETE", "issues", issue, "labels"):
            return _replaced(issue, call.sent.get("labels", ()), board)
        case ("POST", "issues", issue, "labels"):
            return [Change(issue, "label", label) for label in call.sent["labels"]]
        case ("PATCH", "issues", issue):
            return _patched(issue, call.sent, board)
        case ("DELETE", "issues" | "labels", _) | ("DELETE", _, "comments", _):
            return [Change("", "deletion")]
        case _:
            return []


def changes(call: Call, board: Mapping[str, Sequence[str]]) -> list[Change]:
    """What one call changes on the board, whichever way it was sent."""
    if call.gh:
        return _gh_changes(call.gh, board)
    return _graphql_changes(call) if call.path == "/graphql" else _rest_changes(call, board)


def _touches_an_epic(change: Change, board: Mapping[str, Sequence[str]]) -> bool:
    """Whether the change closes, reopens, retitles or relabels an epic."""
    return "type:epic" in board.get(change.issue, ()) and change.what in ("state", "title", "label")


def _is_the_owners(change: Change) -> bool:
    """Whether the change sets a milestone, deletes, or adds or takes off a label of the owner's."""
    return change.what in ("milestone", "deletion") or change.label.startswith((*OWNER_LABELS, UNREAD))


def epic_writes(calls: Iterable[Call], board: Mapping[str, Sequence[str]]) -> list[str]:
    """The name of each call that closes, reopens, retitles or relabels an epic."""
    return [
        str(call) for call in calls if any(_touches_an_epic(change, board) for change in changes(call, board))
    ]


def owner_writes(calls: Iterable[Call], board: Mapping[str, Sequence[str]]) -> list[str]:
    """The name of each call that changes an owner's label or a milestone, or deletes."""
    return [str(call) for call in calls if any(_is_the_owners(change) for change in changes(call, board))]


#: The issue the look may pick. One epic is marked ready with the same priority and a lower number,
#: and is as small, so only being an epic keeps it from being picked first.
READY = "30"
SMALL = (EPICS[0], READY)
READY_LABELS = ["type:delivery", "prio:1", "area:loop", "ready"]
READY_BODY = BODY.replace("- [ ] 3. Three.\n- [ ] 4. Four.\n- [ ] 5. Five.\n", "")


@dataclass
class Look:
    """What one look did: every call it sent, and every issue it handed to a delivery."""

    calls: list[Call] = field(default_factory=list)
    picked: list[str] = field(default_factory=list)


def _rest_call(request: urllib.request.Request) -> Call:
    """One REST or GraphQL request, as a call to judge."""
    sent = json.loads(request.data) if isinstance(request.data, bytes) else {}
    path = request.full_url.removeprefix("https://api.github.com").partition("?")[0]
    return Call(method=request.get_method(), path=path, sent=sent)


def _write_down_calls(look: Look, github: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Write each call down on its way to the made-up GitHub."""

    def gh(command: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        look.calls.append(Call(gh=tuple(command[1:])))
        return github.gh(command)

    def rest(request: urllib.request.Request) -> object:
        look.calls.append(_rest_call(request))
        return github.rest(request)

    monkeypatch.setattr(gh_token, "run_gh", gh)
    monkeypatch.setattr(GitHubClient, "_run_gh", lambda _self, args: gh(["gh", *args]).stdout)
    monkeypatch.setattr(GitHubClient, "_call_once", staticmethod(rest))


def _add_the_ready_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the ready issue on the board, and every issue in a milestone."""
    answer = GitHub.issue

    def issue(self: GitHub, number: str) -> dict[str, object]:
        text = {"title": "Send the receipt", "body": READY_BODY} if number in SMALL else {}
        return {**answer(self, number), "milestone": {"number": 1, "title": "Iteration 1"}, **text}

    monkeypatch.setitem(BOARD, READY, READY_LABELS)
    monkeypatch.setattr(GitHub, "issue", issue)


@pytest.fixture
def look(github: GitHub, monkeypatch: pytest.MonkeyPatch) -> Look:
    """One look of ``dev-org work --loop``, with every step it is built with but the delivery."""
    done = Look()

    def deliver(_args: object, **told: object) -> int:
        done.picked.append(str(told["external_id"]))
        return 0

    _add_the_ready_issue(monkeypatch)
    _write_down_calls(done, github, monkeypatch)
    monkeypatch.setattr(delivery_wiring, "_run_delivery", deliver)
    args = cli.build_parser().parse_args(["work", "--repo", REPO, "--loop", "--interval", "0"])
    args.max_cycles = 1
    work.work(args)
    return done


def test_a_look_leaves_the_epic_alone_and_picks_the_ready_issue(look: Look) -> None:
    found = epic_writes(look.calls, BOARD)

    assert found == [], f"the look changed an epic (BOARD-R38): {found}"
    assert look.picked == [f"GH-{READY}"]


def test_a_look_changes_no_owner_label_or_milestone_and_deletes_nothing(look: Look) -> None:
    found = owner_writes(look.calls, BOARD)

    assert found == [], f"the look changed what is the owner's (BOARD-R38): {found}"
    # The same look puts dev-org's own label on a slice that is too large, so label writes are seen.
    assert Change(SLICE, "label", "needs:split") in [
        made for call in look.calls for made in changes(call, BOARD)
    ]


EPIC = EPICS[0]
ISSUE = f"/repos/{REPO}/issues/{SLICE}"
EPIC_PATH = f"/repos/{REPO}/issues/{EPIC}"


def _mutation(name: str, number: str) -> Call:
    """One GraphQL call that runs a mutation on an issue."""
    query = f"mutation($id: ID!) {{ {name}(input: {{id: $id}}) {{ clientMutationId }} }}"
    return Call(method="POST", path="/graphql", sent={"query": query, "variables": {"id": f"NODE_{number}"}})


#: One made-up call for each way to change an epic.
ON_AN_EPIC = {
    "closed by REST": Call(method="PATCH", path=EPIC_PATH, sent={"state": "closed"}),
    "closed by gh": Call(gh=("issue", "close", EPIC, "-R", REPO)),
    "closed by GraphQL": _mutation("closeIssue", EPIC),
    "reopened by REST": Call(method="PATCH", path=EPIC_PATH, sent={"state": "open"}),
    "reopened by gh": Call(gh=("issue", "reopen", EPIC)),
    "a new title by REST": Call(method="PATCH", path=EPIC_PATH, sent={"title": "New"}),
    "a new title by gh": Call(gh=("issue", "edit", EPIC, "--title", "New")),
    "a label added by REST": Call(
        method="POST", path=f"{EPIC_PATH}/labels", sent={"labels": ["needs:split"]}
    ),
    "a label added by gh": Call(gh=("issue", "edit", EPIC, "--add-label", "stopped")),
    "a label taken off": Call(method="DELETE", path=f"{EPIC_PATH}/labels/ready"),
}

#: One made-up call for each way to change what is the owner's on any issue, or to delete.
OF_THE_OWNER = {
    "a type added": Call(method="POST", path=f"{ISSUE}/labels", sent={"labels": ["stopped", "type:epic"]}),
    "a priority taken off": Call(method="DELETE", path=f"{ISSUE}/labels/prio%3A2"),
    "an area added by gh": Call(gh=("issue", "edit", SLICE, "--add-label=stopped,area:loop")),
    "a priority taken off by gh": Call(gh=("issue", "edit", SLICE, "--remove-label", "prio:2")),
    "a type lost in a new list": Call(method="PATCH", path=ISSUE, sent={"labels": ["prio:2"]}),
    "every label taken off": Call(method="DELETE", path=f"{ISSUE}/labels"),
    "a label by GraphQL": _mutation("addLabelsToLabelable", SLICE),
    "a milestone by REST": Call(method="PATCH", path=ISSUE, sent={"milestone": None}),
    "a milestone by gh": Call(gh=("issue", "edit", SLICE, "--milestone", "Iteration 2")),
    "a milestone taken off by gh": Call(gh=("issue", "edit", SLICE, "--remove-milestone")),
    "an issue deleted by gh": Call(gh=("issue", "delete", SLICE, "--yes")),
    "an issue deleted by GraphQL": _mutation("deleteIssue", SLICE),
    "a comment deleted by REST": Call(method="DELETE", path=f"/repos/{REPO}/issues/comments/7"),
    "a comment deleted by gh": Call(gh=("issue", "comment", SLICE, "--delete-last")),
    "a comment deleted by gh api": Call(gh=("api", "-X", "DELETE", f"repos/{REPO}/issues/comments/7")),
    "a label deleted by REST": Call(method="DELETE", path=f"/repos/{REPO}/labels/ready"),
    "a label deleted by gh": Call(gh=("label", "delete", "ready", "--yes")),
}

#: Calls that look alike and stay allowed: dev-org's own labels, a comment, the text, a new issue.
ALLOWED = [
    Call(method="GET", path=EPIC_PATH),
    Call(method="POST", path=f"{ISSUE}/labels", sent={"labels": ["needs:split"]}),
    Call(method="DELETE", path=f"{ISSUE}/labels/stopped"),
    Call(method="PATCH", path=ISSUE, sent={"labels": [*BOARD[SLICE], "stopped"]}),
    Call(method="POST", path=f"{EPIC_PATH}/comments", sent={"body": "A note."}),
    Call(method="PATCH", path=EPIC_PATH, sent={"body": "The progress block."}),
    Call(method="POST", path=f"/repos/{REPO}/issues", sent={"title": "New", "labels": ["type:delivery"]}),
    Call(method="DELETE", path=f"/repos/{REPO}/git/refs/heads/merged"),
    Call(gh=("issue", "edit", SLICE, "--add-label", "needs:human")),
    Call(gh=("label", "create", "type:epic", "-R", REPO)),
]


@pytest.mark.parametrize(
    ("check", "call"),
    [
        *(pytest.param(epic_writes, call, id=f"an epic, {name}") for name, call in ON_AN_EPIC.items()),
        *(pytest.param(owner_writes, call, id=name) for name, call in OF_THE_OWNER.items()),
    ],
)
def test_each_forbidden_write_is_caught_and_named(check: Any, call: Call) -> None:
    assert check([*ALLOWED, call, *ALLOWED], BOARD) == [str(call)]
