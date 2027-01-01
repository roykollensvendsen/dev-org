"""The real pull request gateway turns a green draft ready (issue #1367).

Until issue #1367 the gateway the loop hands the ready-on-CI look offered no
``check_conclusions``, so every look waited for ever while fakes in the
tests offered it. Here the loop's own gateway is built and only its HTTP
calls to GitHub are stood in.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round
from dev_org.core.merge.drafts.draft_promote import DraftPromoter
from dev_org.entries.commands import work
from dev_org.service import settings

if TYPE_CHECKING:
    import urllib.request
    from pathlib import Path

HEAD = "abc123"


class FakeGitHub:
    """GitHub's HTTP answers for one draft pull request, number 7."""

    def __init__(self, *, state: str = "open", head: str = HEAD, conclusion: str = "success") -> None:
        self.pull: dict[str, Any] = {
            "number": 7,
            "state": state,
            "merged": False,
            "draft": True,
            "node_id": "PR_7",
            "head": {"sha": head},
            "body": "",
        }
        self.conclusion = conclusion
        self.labels_removed: list[str] = []
        self.comments: list[str] = []

    def __call__(self, req: urllib.request.Request) -> Any:
        method, url = req.get_method(), req.full_url
        if url.endswith("/graphql"):
            self.pull["draft"] = False
            return {"data": {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}}
        read = self._read_only(url)
        if read is not None:
            return read
        if "/issues/7/" in url:
            return self._issue_write(method, url, req)
        if url.endswith("/pulls/7"):
            if method == "PATCH":
                self.pull["body"] = json.loads(req.data or b"{}")["body"]  # type: ignore[arg-type]
            return self.pull
        msg = f"unexpected call {method} {url}"
        raise AssertionError(msg)

    def _read_only(self, url: str) -> Any:
        """The checks, branch rule, comparison and job a look reads, or None."""
        if "/check-runs" in url:
            run = {"id": 11, "name": "tests", "status": "completed", "conclusion": self.conclusion}
            return {"check_runs": [run, {"name": "lint", "status": "completed", "conclusion": "success"}]}
        if url.endswith("/branches/main/protection"):  # no rule: every failed check counts
            return {}
        if "/compare/" in url:  # main changed nothing since the head left it (issue #6121)
            return {"ahead_by": 0, "files": []}
        if "/actions/jobs/11" in url:  # the red check's job, whose log names its failure (issue #5151)
            return {"id": 11, "run_id": 5, "steps": []}
        return None

    def _issue_write(self, method: str, url: str, req: urllib.request.Request) -> Any:
        """A label taken off the pull request, or a comment written on it."""
        if method == "DELETE":
            self.labels_removed.append(url.rsplit("/", 1)[-1])
            return []
        assert (method, url.rsplit("/", 1)[-1]) == ("POST", "comments")
        self.comments.append(json.loads(req.data or b"{}")["body"])  # type: ignore[arg-type]
        return {}


def _gateway(monkeypatch: pytest.MonkeyPatch, github: FakeGitHub) -> object:
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    gateway = vars(work)["_pr_gateway"]("owner/repo")
    assert isinstance(gateway, GitHubAdapter)
    monkeypatch.setattr(gateway, "installation_token", lambda: "token")
    monkeypatch.setattr(gateway, "_call_raw", github)
    return gateway


def _register(tmp_path: Path) -> ready_on_ci_round.WaitingDrafts:
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    register.add(
        ready_on_ci.WaitingDraft(
            pr="7",
            head=HEAD,
            criteria={"1": "tests/test_x.py::test_one"},
            closing_line="Closes #1367",
            local_failures=("tests/test_other.py::test_flaky",),
        )
    )
    return register


def test_the_loops_gateway_offers_what_the_look_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = _gateway(monkeypatch, FakeGitHub())
    assert isinstance(gateway, ready_on_ci.CiChecks)
    assert isinstance(gateway, ready_on_ci.PrHeads)
    assert isinstance(gateway, ready_on_ci.PlanChanges)
    assert isinstance(gateway, DraftPromoter)


def test_a_green_head_turns_the_draft_ready(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    github = FakeGitHub()
    gateway = _gateway(monkeypatch, github)
    register = _register(tmp_path)
    events: list[tuple[str, dict[str, object]]] = []

    step = ready_on_ci_round.with_ready_on_ci(
        None, lambda: gateway, lambda n, p: events.append((n, p)), register
    )
    step()

    assert github.pull["draft"] is False
    assert "partial" in github.labels_removed
    assert "Closes #1367" in github.pull["body"]
    assert [comment.splitlines()[-1] for comment in github.comments] == ["<!-- devorg:out-of-draft -->"]
    assert (
        ready_on_ci.READY_EVENT,
        {"pr": "7", "head": HEAD, "local_failures": ["tests/test_other.py::test_flaky"]},
    ) in events
    assert register.all() == ()


def test_a_red_head_keeps_the_draft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    github = FakeGitHub(conclusion="failure")
    gateway = _gateway(monkeypatch, github)
    log = "FAILED tests/test_x.py::test_one - assert 1 == 2"
    monkeypatch.setattr(gateway, "_raw", lambda _method, path: log if path.endswith("/jobs/11/logs") else "")
    events: list[tuple[str, dict[str, object]]] = []
    outcomes = ready_on_ci_round.look_round(gateway, lambda n, p: events.append((n, p)), _register(tmp_path))
    assert outcomes == {"7": ready_on_ci.KEPT_DRAFT}
    assert github.pull["draft"] is True
    red = next(payload for name, payload in events if name == ready_on_ci_round.RED_EVENT)
    assert red["reasons"] == {"tests": [log]}


def test_a_closed_draft_leaves_the_register(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    github = FakeGitHub(state="closed")
    register = _register(tmp_path)
    events: list[tuple[str, dict[str, object]]] = []
    outcomes = ready_on_ci_round.look_round(
        _gateway(monkeypatch, github), lambda n, p: events.append((n, p)), register
    )
    assert outcomes == {"7": ready_on_ci.GONE}
    assert register.all() == ()
    assert (ready_on_ci.GONE_EVENT, {"pr": "7", "head": HEAD, "reason": "closed"}) in events
    assert github.pull["draft"] is True


def test_a_merged_draft_leaves_the_register(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    github = FakeGitHub(state="closed")
    github.pull["merged"] = True
    register = _register(tmp_path)
    outcomes = ready_on_ci_round.look_round(_gateway(monkeypatch, github), lambda *_: None, register)
    assert outcomes == {"7": ready_on_ci.GONE}
    assert register.all() == ()


def test_a_draft_someone_else_turned_ready_leaves_the_register(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Its text and labels are left as that person set them (issue #2925)."""
    github = FakeGitHub()
    github.pull |= {"draft": False, "body": "written by a person"}
    register = _register(tmp_path)
    outcomes = ready_on_ci_round.look_round(_gateway(monkeypatch, github), lambda *_: None, register)
    assert outcomes == {"7": ready_on_ci.GONE}
    assert register.all() == ()
    assert github.pull["body"] == "written by a person"
    assert github.labels_removed == []


@pytest.mark.parametrize(("mergeable", "conflicts"), [(False, True), (None, False), (True, False)])
def test_the_gateway_says_whether_a_draft_conflicts(
    monkeypatch: pytest.MonkeyPatch, *, mergeable: bool | None, conflicts: bool
) -> None:
    """GitHub's own answer decides; one it is still working out is not a conflict."""
    github = FakeGitHub()
    github.pull |= {"mergeable": mergeable, "mergeable_state": "dirty" if conflicts else "unknown"}
    gateway = _gateway(monkeypatch, github)
    assert isinstance(gateway, ready_on_ci.PrHeads)
    assert gateway.pr_head(pr="7")["conflicts"] is conflicts
