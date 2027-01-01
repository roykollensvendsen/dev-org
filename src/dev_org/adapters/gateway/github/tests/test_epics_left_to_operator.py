"""dev-org never closes or reopens an epic; closing one is the operator's (BOARD-R35, issue #6191).

An epic is an issue that collects others, its children. dev-org writes on an
epic: it keeps the epic's progress block true, and says when closing the epic
is the owner's job. These proofs run one look of ``dev-org work --loop``, with
the merge pass that keeps the progress blocks, over the made-up GitHub of
``test_board_forbidden_writes.py``. Two boards are tried: an open epic whose
children are all closed, and a closed epic with a child still open.

Every call the look sends is written down and read as the changes it makes,
with the reader of ``test_board_never_does.py``. A call that opens or closes
an epic, in any form the product can send it, fails the test by its name.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.test_board_forbidden_writes import BOARD, BODY, REPO, GitHub, github

from dev_org import cli
from dev_org.adapters.gateway.github.client import GitHubClient
from dev_org.adapters.gateway.github.tests.test_board_never_does import Call, changes
from dev_org.entries.commands import work
from dev_org.foundation.support import gh_token

if TYPE_CHECKING:
    import subprocess
    import urllib.request
    from collections.abc import Iterable, Mapping, Sequence

__all__ = ["github"]

#: The open epic whose children are all closed, and the closed epic with a child still open.
DONE_EPIC = "10"
CLOSED_EPIC = "11"
EPICS = (DONE_EPIC, CLOSED_EPIC)

#: The children of each epic, and the time GitHub says each issue last changed.
CHILDREN = {"40": DONE_EPIC, "41": DONE_EPIC, "42": CLOSED_EPIC}
CHANGED = "2026-12-31T10:00:00Z"

#: What the progress line says once every child is done (BOARD-R35).
YOURS = "Closing the epic is yours."


@dataclass
class Look:
    """What one look sent: every call, and the address of each REST read."""

    states: Mapping[str, str]
    calls: list[Call] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)


def _answered(states: Mapping[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the made-up GitHub answer each issue with its state, and each child with its epic."""
    answer = GitHub.issue

    def issue(self: GitHub, number: str) -> dict[str, object]:
        state = states.get(number, "open")
        reason = "completed" if state == "closed" else None
        body = f"Part of epic #{CHILDREN[number]}\n\n{BODY}" if number in CHILDREN else BODY
        told = {"state": state, "state_reason": reason, "body": body, "updated_at": CHANGED}
        return {**answer(self, number), **told}

    for number in CHILDREN:
        monkeypatch.setitem(BOARD, number, ["type:delivery", "prio:2"])
    monkeypatch.setattr(GitHub, "issue", issue)


def _in_state(github: GitHub, states: Mapping[str, str], asked: str) -> list[dict[str, object]]:
    """Each issue of the board in the asked state, as a GitHub list answers it."""
    rows = [github.issue(number) for number in BOARD]
    return [row for row in rows if asked in ("all", states.get(str(row["number"]), "open"))]


def _rest_answer(look: Look, github: GitHub, request: urllib.request.Request) -> object:
    """Answer one REST call: the issue list by state, every other call as the made-up GitHub does."""
    url = urlsplit(request.full_url)
    if request.get_method() == "GET" and url.path == f"/repos/{REPO}/issues":
        asked = parse_qs(url.query).get("state", ["open"])[0]
        return _in_state(github, look.states, asked)
    return github.rest(request)


def _gh_answer(look: Look, github: GitHub, command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Answer one ``gh`` command; a list of issues holds only those in the asked state."""
    done = github.gh(command)
    if list(command[1:3]) == ["issue", "list"]:
        asked = command[command.index("--state") + 1] if "--state" in command else "open"
        done.stdout = json.dumps(_in_state(github, look.states, asked))
    return done


def _write_down_calls(look: Look, github: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Write each call down on its way to the made-up GitHub."""

    def gh(command: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        look.calls.append(Call(gh=tuple(command[1:])))
        return _gh_answer(look, github, command)

    def rest(request: urllib.request.Request) -> object:
        sent = json.loads(request.data) if isinstance(request.data, bytes) else {}
        path = request.full_url.removeprefix("https://api.github.com")
        look.calls.append(Call(method=request.get_method(), path=path.partition("?")[0], sent=sent))
        look.reads.append(path)
        return _rest_answer(look, github, request)

    monkeypatch.setattr(gh_token, "run_gh", gh)
    monkeypatch.setattr(GitHubClient, "_run_gh", lambda _self, args: gh(["gh", *args]).stdout)
    monkeypatch.setattr(GitHubClient, "_call_once", staticmethod(rest))


def _one_look(github: GitHub, monkeypatch: pytest.MonkeyPatch, states: Mapping[str, str]) -> Look:
    """One look of ``dev-org work --loop`` over a board whose issues stand in these states."""
    look = Look(states)
    _answered(states, monkeypatch)
    _write_down_calls(look, github, monkeypatch)
    args = cli.build_parser().parse_args(["work", "--repo", REPO, "--loop", "--interval", "0"])
    args.max_cycles = 1
    work.work(args)
    return look


def state_writes(calls: Iterable[Call], epics: Sequence[str]) -> list[str]:
    """The name of each call that closes or reopens one of the epics, however it is sent."""
    return [
        str(call)
        for call in calls
        if any(made.what == "state" and made.issue in epics for made in changes(call, BOARD))
    ]


def _bodies_of(look: Look, epic: str) -> list[str]:
    """Every body the look wrote on one epic."""
    path = f"/repos/{REPO}/issues/{epic}"
    return [str(call.sent["body"]) for call in look.calls if call.path == path and "body" in call.sent]


def test_an_epic_whose_children_are_all_closed_stays_open_and_is_left_to_the_operator(
    github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    look = _one_look(github, monkeypatch, {"40": "closed", "41": "closed"})

    found = state_writes(look.calls, EPICS)

    assert found == [], f"the look closed or reopened an epic (BOARD-R35): {found}"
    bodies = _bodies_of(look, DONE_EPIC)
    assert bodies, "the look wrote no progress block on the epic whose children are all done"
    assert f"**2 of 2 done.** {YOURS}" in bodies[-1]


def test_a_closed_epic_with_an_open_child_is_not_reopened(
    github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    look = _one_look(github, monkeypatch, {CLOSED_EPIC: "closed"})

    found = state_writes(look.calls, EPICS)

    assert found == [], f"the look closed or reopened an epic (BOARD-R35): {found}"
    # The look read every issue, the closed epic and its open child too, so it did not pass unseen.
    assert any(read.startswith(f"/repos/{REPO}/issues?state=all") for read in look.reads)


#: One made-up call for each way to open or close an epic, and calls that look alike and stay allowed.
EPIC_PATH = f"/repos/{REPO}/issues/{DONE_EPIC}"
OPENS_OR_CLOSES = {
    "closed by REST": Call(method="PATCH", path=EPIC_PATH, sent={"state": "closed"}),
    "reopened by REST": Call(
        method="PATCH", path=f"/repos/{REPO}/issues/{CLOSED_EPIC}", sent={"state": "open"}
    ),
    "closed by gh": Call(gh=("issue", "close", DONE_EPIC, "-R", REPO)),
    "reopened by gh": Call(gh=("issue", "reopen", CLOSED_EPIC)),
    "closed by gh api": Call(
        gh=("api", "-X", "PATCH", f"repos/{REPO}/issues/{DONE_EPIC}", "-f", "state=closed")
    ),
    "closed by GraphQL": Call(
        method="POST",
        path="/graphql",
        sent={
            "query": "mutation { closeIssue(input: {issueId: $id}) { clientMutationId } }",
            "variables": {"id": f"NODE_{DONE_EPIC}"},
        },
    ),
}
ALLOWED = [
    Call(method="PATCH", path=EPIC_PATH, sent={"body": f"**2 of 2 done.** {YOURS}"}),
    Call(method="POST", path=f"{EPIC_PATH}/comments", sent={"body": f"Closing epic #{DONE_EPIC} is yours."}),
    Call(method="PATCH", path=f"/repos/{REPO}/issues/40", sent={"state": "closed"}),
    Call(gh=("issue", "close", "40")),
]


@pytest.mark.parametrize("call", OPENS_OR_CLOSES.values(), ids=OPENS_OR_CLOSES.keys())
def test_each_call_that_opens_or_closes_an_epic_is_named(call: Call) -> None:
    assert state_writes([*ALLOWED, call, *ALLOWED], EPICS) == [str(call)]
