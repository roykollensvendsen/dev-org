"""dev-org changes a milestone only when a split copies it (BOARD-R37, issue #6398).

An iteration is a GitHub milestone named ``Iteration <n>``, and the operator
sets it. dev-org reads it, and copies the parent's milestone to each slice of a
split. Otherwise it never opens, closes or changes a milestone, and an issue
without one is picked like any other.

The proofs run the real commands over the made-up GitHub of
``test_board_forbidden_writes.py``, with the pull requests of
``test_delivery_board_writes.py``: one complete ``dev-org deliver``, a look of
``dev-org work --loop`` that arms the merge, and a look after GitHub merged it.
Every call is written down and read for a milestone it sets, clears or makes.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_board_forbidden_writes import BOARD, REPO, GitHub, github

from dev_org import cli
from dev_org.adapters.gateway.github.client import GitHubClient
from dev_org.adapters.gateway.github.tests.test_board_never_does import (
    READY,
    READY_BODY,
    READY_LABELS,
    Call,
    Look,
    _api_call,
    _rest_call,
    _write_down_calls,
    changes,
)
from dev_org.adapters.gateway.github.tests.test_delivery_board_writes import Delivery, delivery, origin
from dev_org.core.plan.slices.split import SplitPart, SplitProposal, render_proposal_comment
from dev_org.core.plan.slices.split.tests.split_board import CRITERIA, issue_body
from dev_org.entries.cli import quality_refresh
from dev_org.entries.commands import approve, work
from dev_org.service.delivery import delivery_wiring

if TYPE_CHECKING:
    import urllib.request
    from collections.abc import Iterable, Sequence
    from pathlib import Path

__all__ = ["delivery", "github", "origin"]

#: The operator's iteration every issue of the board stands in, and one it does not.
ITERATION = {"number": 3, "title": "Iteration 3"}
MILESTONES = [{"number": 2, "title": "Iteration 2"}, ITERATION]

#: The ready issue, and the pull request its delivery opens.
ISSUE = f"/repos/{REPO}/issues/{READY}"
PULL = f"/repos/{REPO}/pulls/50"

#: The options of ``gh issue`` and ``gh pr`` that set or clear a milestone.
MILESTONE_OPTIONS = ("--milestone", "-m", "--remove-milestone")


def _gh_sets_a_milestone(words: Sequence[str]) -> bool:
    """Whether a ``gh`` command makes, closes, edits, sets or clears a milestone."""
    if words[:1] == ("api",):
        return _sets_a_milestone(_api_call(words[1:]))
    made = tuple(words[:2]) in {(kind, verb) for kind in ("issue", "pr") for verb in ("create", "edit")}
    return made and any(word.partition("=")[0] in MILESTONE_OPTIONS for word in words[2:])


def _sets_a_milestone(call: Call) -> bool:
    """Whether a REST or GraphQL call makes, closes, edits, sets or clears a milestone."""
    if call.path == "/graphql":
        told = json.dumps(call.sent).lower()
        return "mutation" in told and "milestone" in told
    if call.method == "GET":
        return False
    return "/milestones" in call.path or "milestone" in call.sent


def milestone_writes(calls: Iterable[Call]) -> list[str]:
    """The name of each call that touches a milestone, whichever way it is sent."""
    return [
        str(call)
        for call in calls
        if (_gh_sets_a_milestone(call.gh) if call.gh else _sets_a_milestone(call))
        or any(change.what == "milestone" for change in changes(call, BOARD))
    ]


def _in_the_iteration(monkeypatch: pytest.MonkeyPatch, *, without: Iterable[str] = ()) -> None:
    """Let GitHub answer every issue in ``Iteration 3``, but those named ``without``."""
    answer = GitHub.issue
    bare = set(without)

    def issue(self: GitHub, number: str) -> dict[str, object]:
        return {**answer(self, number), "milestone": None if number in bare else dict(ITERATION)}

    monkeypatch.setattr(GitHub, "issue", issue)


# -- a look, a delivery and a merge ---------------------------------------------------------------


def _green_and_merging(delivery: Delivery, github: GitHub, tmp_path: Path) -> None:
    """Let the delivered pull request be green on a protected main, with arming switched on."""
    others, pulls = github.rest, delivery.forge.pulls

    def rest(request: urllib.request.Request) -> object:
        call = _rest_call(request)
        if call.path.endswith("/branches/main/protection"):
            return {"required_status_checks": {"contexts": ["checks"]}}
        if call.path.endswith("/check-runs"):
            run = {"name": "checks", "status": "completed", "conclusion": "success"}
            return {"total_count": 1, "check_runs": [run]}
        found = [pull for pull in pulls if call.path.endswith(f"/pulls/{pull['number']}")]
        return found[0] if found and call.method == "GET" else others(request)

    patch = delivery.monkeypatch
    patch.setattr(github, "rest", rest)
    state = tmp_path / "merge-state.json"
    state.write_text(json.dumps({"enabled": True, "shadow_rounds": 0}), encoding="utf-8")
    patch.setenv("DEVORG_MERGE_STATE", str(state))
    # After a merge the loop measures main in a process of its own; the test has no main to measure.
    patch.setattr(quality_refresh, "after_each_merge", lambda step, _refresher: step)
    patch.setattr(delivery_wiring, "_run_delivery", lambda _args, **_told: 0)
    patch.setenv("PATH", str(tmp_path))  # the looks start no program


def _one_look(*words: str) -> None:
    """One look of ``dev-org work --loop``, the merge pass first."""
    args = cli.build_parser().parse_args(["work", "--repo", REPO, "--loop", "--interval", "0", *words])
    args.max_cycles = 1
    work.work(args)


def _github_merges(pull: dict[str, Any]) -> None:
    """GitHub's auto-merge lands the armed pull request on main."""
    pull.update({"state": "closed", "merged": True, "merged_at": "2026-12-31T11:00:00Z"})
    pull["merge_commit_sha"] = "1" * 40


def test_a_look_a_delivery_and_a_merge_never_touch_a_milestone(
    delivery: Delivery, github: GitHub, tmp_path: Path
) -> None:
    _in_the_iteration(delivery.monkeypatch)
    assert delivery.run() == 0
    _green_and_merging(delivery, github, tmp_path)
    _one_look()
    _github_merges(delivery.forge.pulls[0])
    _one_look()

    found = milestone_writes(delivery.calls)

    assert found == [], f"dev-org touched a milestone outside a split (BOARD-R37): {found}"
    # Each step did happen: a complete pull request, the arm, and the merge's note on the issue.
    pull = delivery.forge.pulls[0]
    assert (pull["draft"], pull["merged"]) == (False, True)
    assert (
        Call(gh=("pr", "merge", "--auto", "--rebase", str(pull["number"]), "--repo", REPO)) in delivery.calls
    )
    notes = [str(call.sent.get("body")) for call in delivery.calls if call.path == f"{ISSUE}/comments"]
    assert any(note.startswith("Merged by dev-org") for note in notes)


# -- the pick ---------------------------------------------------------------------------------------

#: A second ready issue beside the first, as small and of the same priority, with a higher number.
NEXT = "31"


def _picked(github: GitHub, monkeypatch: pytest.MonkeyPatch, without: Iterable[str]) -> list[str]:
    """The issues one look hands to a delivery, in order, when those named ``without`` lack a milestone."""
    look, answer = Look(), GitHub.issue

    def issue(self: GitHub, number: str) -> dict[str, object]:
        small = {"title": "Send the receipt", "body": READY_BODY} if number in (READY, NEXT) else {}
        return {**answer(self, number), **small}

    def deliver(_args: object, **told: object) -> int:
        look.picked.append(str(told["external_id"]))
        return 0

    for number in (READY, NEXT):
        monkeypatch.setitem(BOARD, number, READY_LABELS)
    monkeypatch.setattr(GitHub, "issue", issue)
    _in_the_iteration(monkeypatch, without=without)
    _write_down_calls(look, github, monkeypatch)
    monkeypatch.setattr(delivery_wiring, "_run_delivery", deliver)
    # One lane, so the look picks exactly one issue: the one that comes first.
    _one_look("--max-concurrent", "1")
    return look.picked


@pytest.mark.parametrize(
    "without", [(), (READY,), (NEXT,), (READY, NEXT)], ids=["none", "first", "second", "both"]
)
def test_an_issue_without_a_milestone_is_picked_like_any_other(
    github: GitHub, monkeypatch: pytest.MonkeyPatch, without: tuple[str, ...]
) -> None:
    picked = _picked(github, monkeypatch, without=without)

    # BOARD-R15: the same priority and size, so the lower number goes first, milestone or not.
    # Were a missing milestone to push an issue back or forward, "first" or "second" would pick #31.
    assert picked == [f"GH-{READY}"]


# -- the split --------------------------------------------------------------------------------------

#: The parent, too large for one delivery: six criteria, split in three parts. Part 1 keeps it.
PARENT = "16"
MORE = ("The file names the shop at the top.", "The file is named after the day it was made.")
PARENT_BODY = issue_body((*CRITERIA, *MORE))
PROPOSAL = SplitProposal(
    kind="split",
    attempt=1,
    pr=None,
    parts=(
        SplitPart(part=1, criteria=(1, 2), issue=int(PARENT)),
        SplitPart(part=2, criteria=(3, 4), title="The order file has one row for each order line"),
        SplitPart(part=3, criteria=(5, 6), title="The order file says whose and from when it is"),
    ),
)


def _with_a_proposal(github: GitHub, monkeypatch: pytest.MonkeyPatch) -> list[Call]:
    """Let the parent wait for the owner's yes; GitHub answers its milestones and makes new issues."""
    calls: list[Call] = []
    others, answer = github.rest, GitHub.issue
    comment = render_proposal_comment(PROPOSAL, first_paragraph="**Needs you: a split.** Proposed.")

    def rest(request: urllib.request.Request) -> object:
        call = _rest_call(request)
        calls.append(call)
        made = 100 + sum(1 for seen in calls if (seen.method, seen.path) == ("POST", f"/repos/{REPO}/issues"))
        answers = {
            ("GET", f"/repos/{REPO}/milestones"): MILESTONES,
            ("GET", f"/repos/{REPO}/issues/{PARENT}/comments"): [{"body": comment}],
            ("POST", f"/repos/{REPO}/issues"): {"number": made},
        }
        known = answers.get((call.method, call.path))
        return others(request) if known is None else known

    def issue(self: GitHub, number: str) -> dict[str, object]:
        return {**answer(self, number), **({"body": PARENT_BODY} if number == PARENT else {})}

    monkeypatch.setitem(BOARD, PARENT, ["type:delivery", "prio:3", "ready", "needs:split"])
    monkeypatch.setattr(GitHub, "issue", issue)
    _in_the_iteration(monkeypatch)
    monkeypatch.setattr(GitHubClient, "_call_once", staticmethod(rest))
    return calls


def test_a_split_copies_the_parents_milestone_to_each_slice(
    github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _with_a_proposal(github, monkeypatch)

    assert approve.approve(cli.build_parser().parse_args(["approve", PARENT, "--repo", REPO])) == 0

    created = [call for call in calls if (call.method, call.path) == ("POST", f"/repos/{REPO}/issues")]
    assert [call.sent["title"] for call in created] == [part.title for part in PROPOSAL.parts[1:]]
    # Each new slice is made in the parent's iteration, the number GitHub gives ``Iteration 3``.
    assert [call.sent.get("milestone") for call in created] == [ITERATION["number"]] * len(created)
    # Making a slice in that milestone is the only milestone call the split sends.
    assert milestone_writes(calls) == [str(call) for call in created]


#: One made-up call for each way to touch a milestone, and calls that look alike and stay allowed.
TOUCHES = {
    "set by REST": Call(method="PATCH", path=ISSUE, sent={"milestone": 2}),
    "cleared by REST": Call(method="PATCH", path=ISSUE, sent={"milestone": None}),
    "set on a pull request by REST": Call(method="PATCH", path=PULL, sent={"milestone": 2}),
    "an issue made in one": Call(method="POST", path=f"/repos/{REPO}/issues", sent={"milestone": 2}),
    "a milestone made": Call(method="POST", path=f"/repos/{REPO}/milestones", sent={"title": "Iteration 4"}),
    "a milestone closed": Call(method="PATCH", path=f"/repos/{REPO}/milestones/3", sent={"state": "closed"}),
    "a milestone deleted": Call(method="DELETE", path=f"/repos/{REPO}/milestones/3"),
    "set by gh": Call(gh=("issue", "edit", READY, "--milestone", "Iteration 2")),
    "cleared by gh": Call(gh=("issue", "edit", READY, "--remove-milestone")),
    "set on a pull request by gh": Call(gh=("pr", "edit", "50", "--milestone=Iteration 2")),
    "made with a pull request by gh": Call(gh=("pr", "create", "-m", "Iteration 2")),
    "closed by gh api": Call(gh=("api", "-X", "PATCH", f"repos/{REPO}/milestones/3", "-f", "state=closed")),
    "set by GraphQL": Call(
        method="POST",
        path="/graphql",
        sent={"query": "mutation { updatePullRequest(input: {milestoneId: $id}) { clientMutationId } }"},
    ),
}
ALLOWED = [
    Call(method="GET", path=f"/repos/{REPO}/milestones"),
    Call(method="GET", path=ISSUE),
    Call(method="PATCH", path=ISSUE, sent={"body": "Done in Iteration 3."}),
    Call(method="POST", path=f"{ISSUE}/comments", sent={"body": "Merged; the milestone stays."}),
    Call(method="POST", path=f"/repos/{REPO}/issues", sent={"title": "New", "labels": ["ready"]}),
    Call(method="POST", path="/graphql", sent={"query": "query { issue { milestone { title } } }"}),
    Call(gh=("pr", "merge", "--auto", "--rebase", "50", "--repo", REPO)),
    Call(gh=("issue", "list", "--json", "number,milestone")),
]


@pytest.mark.parametrize("call", TOUCHES.values(), ids=TOUCHES.keys())
def test_each_call_that_touches_a_milestone_is_named(call: Call) -> None:
    assert milestone_writes([*ALLOWED, call, *ALLOWED]) == [str(call)]
