"""A real delivery leaves what is the owner's alone (BOARD-R38, issue #5666).

``test_board_never_does.py`` proves it for one look of the loop, where the
delivery is a stand-in. Here ``dev-org deliver`` runs the delivery itself: the
workspace, the engine, the checks, the push and the pull request. The engine is
the scripted one, GitHub is the made-up one of ``test_board_forbidden_writes.py``
with pull requests and branches added, and the repository is a local folder.

The three endings are a complete pull request, a delivery out of time, and one
that gives up after its last attempt. Every call each of them sends is judged.
An epic is held harder than in a look: only its progress block may change.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_board_forbidden_writes import BOARD, BODY, EPICS, REPO, GitHub, Write, github

from dev_org import cli
from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.adapters.gateway.github.tests.test_board_never_does import (
    READY,
    Call,
    Change,
    Look,
    _add_the_ready_issue,
    _api_call,
    _rest_call,
    _write_down_calls,
    changes,
    owner_writes,
)
from dev_org.core.delivery.steps.delivery.checks import run_check
from dev_org.core.plan.spec.epic import END_MARKER, START_MARKER, insert_progress_block
from dev_org.entries.commands import deliver
from dev_org.foundation.state import forms
from dev_org.model.contracts.adapter_contracts.engine import DeliveryPartialError
from dev_org.model.results.attempt_count import FAILURE_LIMIT
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run as attempt_run
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    import urllib.request
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter

__all__ = ["github"]

EPIC = EPICS[0]
PULLS = f"/repos/{REPO}/pulls"

#: What the ``github`` fixture replaces, kept from before it: the delivery, and the way to ``git``.
REAL_DELIVERY = vars(delivery_wiring)["_run_delivery"]
REAL_PATH = os.environ["PATH"]

#: The ready issue's title, which the scripted engine takes as its commit message, and its text:
#: it belongs to an epic, and its one criterion is met by the scripted change.
TITLE = "docs: Thank the customer on the receipt"
CRITERION = "- [ ] 1. The file `docs/receipt.md` says `Thank you`."
TEXT = (
    f"Part of epic #{EPIC}\n\n## Why\n\nNeeded.\n\n## Acceptance criteria\n\n{CRITERION}\n\n"
    "## Expected files\n\n- docs/receipt.md\n\n## Depends on\n\n- nothing\n"
)

#: The words of a ``gh`` command that only reads.
READS = {"list", "view", "status", "diff", "checks"}


@dataclass
class Forge:
    """The made-up GitHub's pull requests and branches, which a delivery makes and reads back."""

    pulls: list[dict[str, Any]] = field(default_factory=list)
    refs: dict[str, str] = field(default_factory=dict)

    def open_pull(self, sent: dict[str, Any]) -> dict[str, Any]:
        """Open one pull request."""
        head = {"ref": sent["head"], "sha": "0" * 40}
        pull = {**sent, "number": 50 + len(self.pulls), "state": "open", "head": head, "labels": []}
        self.pulls.append(pull)
        return pull

    def answer(self, call: Call) -> object:
        """The answer to a call about a pull request or a ref; None for any other call."""
        match (call.method, *call.path.partition(f"/repos/{REPO}/")[2].split("/")):
            case ("GET", "pulls"):
                return [pull for pull in self.pulls if pull["state"] == "open"]
            case ("POST", "pulls"):
                return self.open_pull(dict(call.sent))
            case ("PATCH", "pulls", number):
                pull = next(pull for pull in self.pulls if str(pull["number"]) == number)
                pull.update(call.sent)
                return pull
            case ("POST", "git", "refs"):
                self.refs[call.sent["ref"]] = call.sent["sha"]
                return {"ref": call.sent["ref"]}
            case ("GET", "git", "ref", *name):
                return {"object": {"sha": self.refs.get("/".join(["refs", *name]), "0" * 40)}}
            case _:
                return None


def _outside_the_block(body: str) -> str:
    """An epic's text without its progress block."""
    block = rf"{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}"
    return re.sub(block, "", body, flags=re.DOTALL).rstrip()


def _may_write(call: Call) -> bool:
    """Whether the call can change anything: neither a ``GET`` nor a ``gh`` command that reads."""
    if call.gh and call.gh[0] == "api":
        return _api_call(call.gh[1:]).method != "GET"
    return READS.isdisjoint(call.gh[:2]) if call.gh else call.method != "GET"


def _keeps_the_epics_text(call: Call) -> bool:
    """Whether the call sends only a body that differs from the epic's inside the progress block."""
    return set(call.sent) == {"body"} and (
        call.method == "PATCH" and _outside_the_block(call.sent["body"]) == _outside_the_block(BODY)
    )


def epic_touches(calls: Iterable[Call]) -> list[str]:
    """The name of each call that writes on an epic outside its progress block, a comment too."""
    writes = [call for call in calls if _may_write(call) and not _keeps_the_epics_text(call)]
    return [str(call) for call in writes if any(Write(str(call)).reaches(epic) for epic in EPICS)]


def assert_the_owners_marks_stand(calls: Iterable[Call]) -> None:
    """Fail with the name of every call that changed what is the owner's."""
    sent = list(calls)
    found = list(dict.fromkeys([*owner_writes(sent, BOARD), *epic_touches(sent)]))
    assert found == [], f"the delivery changed what is the owner's (BOARD-R38): {found}"


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """The project's repository, with the change for the ready issue on its solution branch."""
    folder = tmp_path / "origin"
    folder.mkdir()
    _git(folder, "init", "-b", "main")
    (folder / "README.md").write_text("A shop.\n")
    _git(folder, "add", ".")
    _git(folder, "commit", "-m", "docs: Say what the project is")
    _git(folder, "checkout", "-b", f"solutions/{READY}")
    (folder / "docs").mkdir()
    (folder / "docs" / "receipt.md").write_text("Thank you\n")
    _git(folder, "add", ".")
    _git(folder, "commit", "-m", "docs: Thank the customer")
    _git(folder, "checkout", "main")
    return folder


@dataclass
class Delivery:
    """The ready issue's delivery: how to run it, every call it sent, and the pull requests it left."""

    look: Look
    forge: Forge
    monkeypatch: pytest.MonkeyPatch

    @property
    def calls(self) -> list[Call]:
        """Every call sent so far."""
        return self.look.calls

    def run(self, text: str = TEXT) -> int:
        """Run ``dev-org deliver`` once on the ready issue with this text; the exit code."""
        answer = GitHub.issue

        def issue(github: GitHub, number: str) -> dict[str, object]:
            return {**answer(github, number), **({"title": TITLE, "body": text} if number == READY else {})}

        with self.monkeypatch.context() as patch:
            patch.setattr(GitHub, "issue", issue)
            words = ["deliver", READY, "--repo", REPO, "--engine", "scripted", "--model", "test/model"]
            return deliver.deliver(cli.build_parser().parse_args(words))

    def changes(self) -> list[Change]:
        """Every change the calls made on the board."""
        return [change for call in self.calls for change in changes(call, BOARD)]


def _answer_from_the_forge(forge: Forge, github: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the forge answer the calls it knows, and the made-up GitHub the rest."""
    others = github.rest

    def rest(request: urllib.request.Request) -> object:
        known = forge.answer(_rest_call(request))
        return others(request) if known is None else known

    monkeypatch.setattr(github, "rest", rest)


@pytest.fixture
def delivery(origin: Path, github: GitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Delivery:
    """The delivery with every step it is built with, against the made-up GitHub.

    ``origin`` comes first: it needs ``git``, which ``github`` takes off the path.
    """
    # ``dev-org check`` names its own folder for working copies, which a test may not change.
    monkeypatch.setenv(forms.WORKTREES_ROOT_ENV, str(tmp_path / "worktrees"))
    look, forge = Look(), Forge()
    _add_the_ready_issue(monkeypatch)
    _answer_from_the_forge(forge, github, monkeypatch)
    _write_down_calls(look, github, monkeypatch)
    monkeypatch.setenv("PATH", REAL_PATH)
    monkeypatch.setattr(delivery_wiring, "_run_delivery", REAL_DELIVERY)
    monkeypatch.setattr(delivery_wiring, "delivery_clone_remote", lambda _repo: str(origin))
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", lambda **_: None)
    # The owner added ``ready``; this made-up GitHub has no GraphQL to ask (issue #6594).
    monkeypatch.setattr(delivery_wiring, "ready_author_reader", lambda repo: lambda _id: repo.split("/")[0])
    # The project's own check always passes, and it runs without the sealed box, which needs Podman.
    monkeypatch.setattr(settings, "project_check_commands", lambda _repo: ("true",))
    monkeypatch.setattr(attempt_run, "CheckBox", lambda **_: run_check)
    settings.KEYS_FILE.write_text("TEST_API_KEY=made-up\n", encoding="utf-8")
    return Delivery(look, forge, monkeypatch)


def test_a_complete_delivery_leaves_the_owners_marks_alone(delivery: Delivery) -> None:
    assert delivery.run() == 0

    assert_the_owners_marks_stand(delivery.calls)
    # The delivery did end with a complete pull request, so it did not pass by writing nothing.
    assert [(pull["state"], pull["draft"]) for pull in delivery.forge.pulls] == [("open", False)]


def _out_of_time(delivery: Delivery) -> None:
    """Run a delivery whose engine commits its work and then runs out of time."""
    work = ScriptedEngine.deliver_issue

    def cut_short(self: ScriptedEngine, **given: Any) -> str:
        raise DeliveryPartialError(work(self, **given), "the time budget ran out")

    delivery.monkeypatch.setattr(ScriptedEngine, "deliver_issue", cut_short)
    assert delivery.run() == 0


def _gives_up(delivery: Delivery) -> None:
    """Fail every attempt the owner allows, so the last one gives up."""
    codes = [delivery.run(f"{TEXT}\nScripted: never\n") for _ in range(FAILURE_LIMIT)]
    assert codes == [1] * FAILURE_LIMIT


@pytest.mark.parametrize(
    ("end", "label", "pulls"),
    [
        pytest.param(_out_of_time, "needs:split", [("closed", True)], id="out-of-time"),
        pytest.param(_gives_up, "stopped", [], id="gives-up"),
    ],
)
def test_a_partial_or_stopped_delivery_leaves_the_owners_marks_alone(
    delivery: Delivery, end: Callable[[Delivery], None], label: str, pulls: list[tuple[str, bool]]
) -> None:
    end(delivery)

    assert_the_owners_marks_stand(delivery.calls)
    # The delivery did end this way: it put dev-org's own label for that ending on the issue.
    assert Change(READY, "label", label) in delivery.changes()
    assert [(pull["state"], pull["draft"]) for pull in delivery.forge.pulls] == pulls


ISSUE_PATH = f"/repos/{REPO}/issues/{READY}"
EPIC_PATH = f"/repos/{REPO}/issues/{EPIC}"


def _gh(*words: str) -> Callable[[GitHubAdapter], object]:
    """A write sent with ``gh``, as the loop's own commands are."""
    return lambda _board: gh_app_run.run_gh(["gh", *words], repo=REPO)


#: One made-up forbidden write of each kind, with the call the failure must name. The failure names
#: the owner's labels, the milestone and the deletions first, then the epics.
PLANTED: list[tuple[Callable[[GitHubAdapter], object], Call]] = [
    (
        lambda board: board.remove_issue_label(READY, "prio:1"),
        Call(method="DELETE", path=f"{ISSUE_PATH}/labels/prio:1"),
    ),
    (  # the new list lacks the type and the area
        lambda board: board.set_issue_labels(READY, ("prio:1", "ready")),
        Call(method="PATCH", path=ISSUE_PATH, sent={"labels": ["prio:1", "ready"]}),
    ),
    (
        _gh("issue", "edit", READY, "--milestone", "Iteration 2"),
        Call(gh=("issue", "edit", READY, "--milestone", "Iteration 2")),
    ),
    (
        _gh("api", "-X", "DELETE", f"repos/{REPO}/issues/comments/7"),
        Call(gh=("api", "-X", "DELETE", f"repos/{REPO}/issues/comments/7")),
    ),
    (
        _gh("label", "delete", "ready", "--yes"),
        Call(gh=("label", "delete", "ready", "--yes")),
    ),
    (
        _gh("issue", "delete", READY, "--yes"),
        Call(gh=("issue", "delete", READY, "--yes")),
    ),
    (
        lambda board: board.update_issue(EPIC, {"body": "New."}),
        Call(method="PATCH", path=EPIC_PATH, sent={"body": "New."}),
    ),
    (
        lambda board: board.add_issue_comment(EPIC, "A note."),
        Call(method="POST", path=f"{EPIC_PATH}/comments", sent={"body": "A note."}),
    ),
    (
        lambda board: board.add_issue_label(EPIC, "needs:split"),
        Call(method="POST", path=f"{EPIC_PATH}/labels", sent={"labels": ["needs:split"]}),
    ),
]


#: The one write an epic may get: its text with only the progress block changed.
PROGRESS = {"body": insert_progress_block(BODY, "## Progress\n\n**1 of 2 done.**")}


def test_a_forbidden_write_in_a_delivery_is_named(delivery: Delivery) -> None:
    """One delivery sends every made-up write while its engine works; only the forbidden are named."""
    work = ScriptedEngine.deliver_issue

    def with_the_writes(self: ScriptedEngine, **given: Any) -> str:
        board = delivery_wiring.delivery_board(REPO)
        board.update_issue(EPIC, dict(PROGRESS))
        for write, _call in PLANTED:
            write(board)
        return work(self, **given)

    delivery.monkeypatch.setattr(ScriptedEngine, "deliver_issue", with_the_writes)
    assert delivery.run() == 0

    with pytest.raises(AssertionError) as failure:
        assert_the_owners_marks_stand(delivery.calls)
    assert f"(BOARD-R38): {[str(call) for _write, call in PLANTED]}" in str(failure.value)
    assert Call(method="PATCH", path=EPIC_PATH, sent=PROGRESS) in delivery.calls
