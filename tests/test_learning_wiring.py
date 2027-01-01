"""A delivery that had to fight is asked what it taught once it merges; a clean one is not (issue #5798)."""

from __future__ import annotations

import argparse
import importlib
import json
import pathlib
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.core.merge.drafts import ready_on_ci_round, stranded_drafts
from dev_org.core.merge.steps.merge import MergeStateStore
from dev_org.entries.cli import learning_wiring, quality_refresh
from dev_org.entries.commands.merge import merge_step_wiring
from dev_org.entries.commands.work import workspace_round
from dev_org.service import settings
from dev_org.service.delivery import engine_facts
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.loop_wiring import merge_step as loop_merge_step

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
check_pr_body = importlib.import_module("check_pr_body")

SKILL = "skills/dev-org-testing/SKILL.md"
GUIDE = "src/dev_org/core/AGENTS.md"
RISKY = "src/dev_org/foundation/policy/AGENTS.md"
SKILL_TEXT = "# Testing\n\nRun the module's own tests first.\n"
LEARNED = SKILL_TEXT + "Give a fake clock to a test that waits.\n"
OWN = "fix: Keep it\n\nIssue: #10\nAttempt: a-1\nEngine: e\nModel: m\nSession: s"
BY_HAND = "fix: Mend it by hand\n\nIssue: #10\nEngine: e\nModel: m\nSession: supervisor-1"

type Trouble = tuple[str, dict[str, object]]

RED: Trouble = ("ci.failed_again", {"pr": "20"})
CONFLICT: Trouble = ("merge.conflict_returned", {"pr": "20"})
SECOND_TRY: Trouble = ("delivery.ended", {"issue": "GH-10", "attempt_id": "a-2"})


def _git(folder: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    done = subprocess.run(
        ["git", "-C", str(folder), *who, *args], capture_output=True, text=True, check=True, timeout=60
    )
    return done.stdout


@dataclass
class _Forge:
    """GitHub with two merged deliveries, and the pull requests opened and armed on it."""

    messages: list[str] = field(default_factory=lambda: [OWN])
    opened: list[dict[str, Any]] = field(default_factory=list)
    armed: list[str] = field(default_factory=list)

    def pr_commit_messages(self, *, pr: str) -> list[str]:
        assert pr in {"20", "30"}
        return self.messages

    def pr_files(self, *, pr: str) -> list[str]:
        return ["src/dev_org/core/sub/clock.py", f"tests/test_{pr}.py"]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        return [{"body": "", "line_comments": [{"body": f"Use a fake clock in {pr}."}]}]

    def recently_merged_prs(self) -> list[dict[str, object]]:
        said = {"title": "Mend the clock", "body": "The pull request's text."}
        return [{"number": number, **said} for number in ("20", "30")]

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"title": f"Issue {external_id}", "body": "The issue's text."}

    def open_pr(self, **asked: object) -> str:
        self.opened.append(asked)
        return "21"

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        assert actor
        assert context
        self.armed.append(pr)


@dataclass(frozen=True)
class _Answer:
    text: str = ""
    error: str = ""


@dataclass
class _Loop:
    """The real merge step over a fake merge, a fake engine and a fake forge."""

    checkout: Path
    forge: _Forge = field(default_factory=_Forge)
    answer: _Answer = field(default_factory=lambda: _Answer("nothing new"))
    prompts: list[str] = field(default_factory=list)
    events: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    threads: list[str] = field(default_factory=list)

    def ask(self, prompt: str) -> _Answer:
        self.prompts.append(prompt)
        self.threads.append(threading.current_thread().name)
        return self.answer

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))
        self.write(kind, payload)

    @staticmethod
    def write(kind: str, payload: dict[str, object], at: datetime | None = None) -> None:
        """Append one record to the trace, as the loop's own journal does."""
        when = (at or datetime.now(UTC)).isoformat()
        with (settings.CONFIG_DIR / "follow.jsonl").open("a", encoding="utf-8") as trace:
            trace.write(json.dumps({"event_type": kind, "occurred_at": when, "payload": payload}) + "\n")

    def merge(self, *trouble: Trouble, at: datetime | None = None) -> None:
        """Write one delivery's trace: opened, its trouble, and merged."""
        self.write("pr.opened", {"pr": "20", "issue": "GH-10"})
        self.write("delivery.ended", {"issue": "GH-10", "attempt_id": "a-1"})
        for kind, payload in trouble:
            self.write(kind, payload)
        self.write("pr.merged", {"pr": "20"}, at)

    def step(self) -> None:
        """One look's merge step, built by the same wiring the loop uses."""
        args = argparse.Namespace(repo="owner/repo", loop=False)
        step, _ = merge_step_wiring.step_and_timer(args, self.emit, self.board, self.board)
        assert step is not None
        assert step() == "merged #20"

    def board(self, _repo: str) -> GitHubAdapter:
        return cast("GitHubAdapter", self.forge)

    def told(self, kind: str) -> list[dict[str, object]]:
        return [payload for name, payload in self.events if name == kind]


def _lesson(text: str, path: str = SKILL) -> _Answer:
    return _Answer(json.dumps({"path": path, "text": text}))


@pytest.fixture
def loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Loop:
    """A checkout with a remote main, and the merge step's other parts as stand-ins."""
    origin, checkout = tmp_path / "origin.git", tmp_path / "checkout"
    checkout.mkdir()
    _git(checkout, "init", "--quiet", "--initial-branch=main")
    guides = {SKILL: SKILL_TEXT, GUIDE: f"# Core\n\n- [testing](../../../{SKILL})\n", RISKY: "# Policy\n"}
    for name, text in guides.items():
        (checkout / name).parent.mkdir(parents=True)
        (checkout / name).write_text(text)
    _git(checkout, "add", ".")
    _git(checkout, "commit", "--quiet", "-m", "start")
    _git(tmp_path, "clone", "--quiet", "--bare", str(checkout), str(origin))
    _git(checkout, "remote", "add", "origin", str(origin))

    def nothing(*_args: object, **_kwargs: object) -> None:
        return None

    made = _Loop(checkout)
    monkeypatch.setattr(learning_wiring, "default_workspace", lambda: checkout)
    monkeypatch.setattr(engine_facts, "ClaudeCodeReader", lambda _checkout: made.ask)
    monkeypatch.setattr(loop_merge_step, "loop_red_sweep", lambda _board, _emit: nothing)
    monkeypatch.setattr(ready_on_ci_round.WAITING, "all", list)
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda *_a, **_k: lambda: "merged #20")
    monkeypatch.setattr(workspace_round, "sweeping", lambda step, _repo, _emit: step)
    monkeypatch.setattr(quality_refresh, "after_each_merge", lambda step, _refresher: step)
    monkeypatch.setattr(stranded_drafts, "adopt_orphans", nothing)
    return made


@pytest.mark.parametrize(
    ("trouble", "message", "reason"),
    [
        ([RED], OWN, "a CI run was red"),
        ([SECOND_TRY], OWN, "it took more than one attempt"),
        ([CONFLICT], OWN, "a conflict with main was resolved"),
        ([], BY_HAND, "it holds a commit the delivery did not make"),
        ([], OWN, None),
    ],
    ids=["red CI", "two attempts", "conflict", "hand fix", "clean"],
)
def test_only_a_delivery_that_had_to_fight_is_asked_and_the_journal_says_why(
    loop: _Loop, trouble: list[Trouble], message: str, reason: str | None
) -> None:
    loop.forge.messages = [OWN, message]
    loop.merge(*trouble)
    loop.step()
    asked = [] if reason is None else [{"issue": "10", "pr": "20", "reason": reason}]
    assert loop.told("learning.asked") == asked
    assert len(loop.prompts) == len(asked)


def test_a_red_merge_gives_one_learning_pull_request_and_a_clean_one_no_session(loop: _Loop) -> None:
    """The whole way: the merge step, the session, the pushed branch, the label and auto-merge."""
    loop.answer = _lesson(LEARNED)
    loop.merge()
    loop.step()
    assert loop.prompts == []
    assert loop.forge.opened == []

    loop.merge(RED)
    loop.step()
    loop.step()  # a loop started again reads the whole trace and asks no merge twice
    assert len(loop.prompts) == 1
    assert [asked["labels"] for asked in loop.forge.opened] == [("learning",)]
    assert loop.forge.armed == ["21"]
    assert MergeStateStore().load().armed_open == {"21": learning_wiring.MERGE_RULE}
    assert loop.told("learning.skipped") == []
    assert _git(loop.checkout, "show", f"origin/{loop.forge.opened[0]['branch']}:{SKILL}") == LEARNED


def test_the_session_reads_the_delivery_and_its_modules_guides(loop: _Loop) -> None:
    loop.merge(RED)
    loop.step()
    for part in (
        "The issue's text.",
        "The pull request's text.",
        "Use a fake clock in 20.",
        SKILL_TEXT,
        RISKY,
    ):
        assert part in loop.prompts[0]
    assert "# Policy" not in loop.prompts[0]  # another module's guide is named, not shown


def test_the_pull_request_follows_the_layout_every_body_is_checked_against(loop: _Loop) -> None:
    loop.answer = _lesson(LEARNED)
    loop.merge(RED)
    loop.step()
    asked = loop.forge.opened[0]
    assert asked["draft"] is False
    assert check_pr_body.faults(asked["body"]) == ([], [])


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (_Answer("Nothing new."), "nothing new"),
        (_lesson(SKILL_TEXT), "nothing new"),
        (_lesson("x\n", "src/dev_org/cli.py"), "src/dev_org/cli.py is neither a skill nor an expert file"),
        (_Answer(error="claude is not installed"), "claude is not installed"),
    ],
    ids=["nothing new", "unchanged", "refused", "broken session"],
)
def test_what_opens_no_pull_request_is_skipped_with_its_reason(
    loop: _Loop, answer: _Answer, reason: str
) -> None:
    loop.answer = answer
    loop.merge(RED)
    loop.step()
    assert loop.told("learning.skipped") == [{"issue": "10", "pr": "20", "reason": reason}]
    assert loop.forge.opened == []


def test_a_refused_lesson_is_skipped_and_the_next_sound_one_opens_armed(loop: _Loop) -> None:
    loop.answer = _lesson("x\n", "src/dev_org/cli.py")
    loop.merge(RED)
    loop.step()
    assert [skipped["pr"] for skipped in loop.told("learning.skipped")] == ["20"]
    assert loop.forge.opened == []

    loop.answer = _lesson(LEARNED)
    loop.write("pr.opened", {"pr": "30", "issue": "GH-11"})
    loop.write("ci.rerun", {"pr": "30"})
    loop.write("pr.merged", {"pr": "30"})
    loop.step()
    assert [asked["labels"] for asked in loop.forge.opened] == [("learning",)]
    assert loop.forge.armed == ["21"]
    assert len(loop.told("learning.skipped")) == 1


def test_a_lesson_in_a_high_risk_folder_waits_for_its_review_unarmed(loop: _Loop) -> None:
    loop.answer = _lesson("# Policy\n\nAsk the owner first.\n", RISKY)
    loop.merge(RED)
    loop.step()
    assert len(loop.forge.opened) == 1
    assert loop.forge.armed == []
    assert "merge denied" in str(loop.told("learning.opened")[0]["unarmed"])


def test_a_merge_from_before_the_loop_started_is_history(loop: _Loop) -> None:
    loop.merge(RED, at=datetime.now(UTC) - timedelta(hours=3))
    loop.step()
    assert loop.told("learning.asked") == []


def test_a_running_loop_asks_on_a_thread_of_its_own(loop: _Loop, monkeypatch: pytest.MonkeyPatch) -> None:
    """A session runs for minutes, so the loop's merges never wait for one."""
    done = threading.Event()
    emit = loop.emit

    def noting(kind: str, payload: dict[str, object]) -> None:
        emit(kind, payload)
        if kind == "learning.skipped":
            done.set()

    monkeypatch.setattr(loop, "emit", noting)
    loop.merge(RED)
    args = argparse.Namespace(repo="owner/repo", loop=True)
    _, timer = merge_step_wiring.step_and_timer(args, loop.emit, loop.board, loop.board)
    assert timer is not None
    timer.run_if_due()
    assert done.wait(30)
    assert loop.threads == ["module-learning"]


def test_a_failing_step_leaves_the_merge_pass_its_answer() -> None:
    def broken() -> None:
        msg = "the trace cannot be read"
        raise OSError(msg)

    passed: Callable[[], str] = learning_wiring.after_each_merge(lambda: "merged #20", broken)
    assert passed() == "merged #20"
