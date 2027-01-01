"""A ready pull request whose required checks never finish is named (issue #2723, epic #1605).

Each test runs the loop's own merge pass with the real GitHub adapter; only
GitHub's answers are stand-ins. The clock moves between passes, so a wait of
an hour takes no time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass as core_merge_pass
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.model.slices.slice_parser import parse_slice
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Mapping

START = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
ROOT = Path(__file__).parent.parent
RULE = "checks-unfinished"

#: The checks main requires; ``extra`` below is one it does not.
REQUIRED = ("docs", "tests")
DONE = {"docs": "success", "tests": "success"}
HANGS = {"docs": "success", "tests": "in_progress"}
NEVER_STARTED = {"docs": "success"}
#: What belongs to the pull request itself, so a change to it moves its last update on GitHub.
PULL_FIELDS = {"head", "draft", "labels", "paths"}


class Clock(datetime):
    """The watch's clock, moved by the test."""

    instant = START

    @classmethod
    def now(cls, tz: object = None) -> Any:
        del tz
        return cls.instant


@dataclass
class Hub:
    """GitHub with one open pull request; ``checks`` of None cannot be read."""

    checks: dict[str, str] | None = field(default_factory=lambda: dict(HANGS))
    head: str = "first"
    draft: bool = False
    labels: tuple[str, ...] = ()
    paths: tuple[str, ...] = ("src/dev_org/cli.py",)
    protection_readable: bool = True
    #: Moved by every change to the pull request, as GitHub does (issue #6732).
    updated_at: datetime = START

    def main_sha(self) -> str:
        """Main's head commit, which stays put here."""
        return "main"

    def pull(self) -> dict[str, object]:
        """The pull request as GitHub's own answer holds it."""
        return {
            "number": 7,
            "title": "feat: change 7",
            "body": "",
            "head": {"ref": "devorg/7-change", "sha": self.head},
            "user": {"login": "dev-org[bot]"},
            "draft": self.draft,
            "labels": [{"name": name} for name in self.labels],
            "auto_merge": None,
            "mergeable_state": "blocked",
            "updated_at": self.updated_at.isoformat(),
        }

    def runs(self) -> dict[str, object]:
        """The check runs on the head commit, or the error GitHub gives instead."""
        if self.checks is None:
            error = "GitHub answered 502"
            raise RuntimeError(error)
        runs = [_run(name, end) for name, end in self.checks.items()]
        return {"total_count": len(runs), "check_runs": runs}

    def protection(self) -> dict[str, object]:
        """Main's protection, or the error GitHub gives instead."""
        if not self.protection_readable:
            error = "GitHub answered 502"
            raise RuntimeError(error)
        return {"required_status_checks": {"contexts": list(REQUIRED), "strict": False}}

    def one(self, path: str) -> dict[str, object]:
        """The answer to a read of one thing."""
        if "/check-runs" in path:
            return self.runs()
        if path.endswith("/protection"):
            return self.protection()
        return (
            self.pull()
            if path.endswith("/pulls/7")
            else {"number": 7, "state": "open", "object": {"sha": self.main_sha()}}
        )

    def many(self, path: str) -> list[dict[str, object]]:
        """The answer to a read of a list."""
        if "/pulls?" in path:
            return [self.pull()]
        return [{"filename": name} for name in self.paths] if "/files" in path else []


def _run(name: str, end: str) -> dict[str, object]:
    """One check run; an ``end`` that is not a conclusion is a status it still has."""
    running = end in {"queued", "in_progress"}
    return {
        "name": name,
        "status": end if running else "completed",
        "conclusion": None if running else end,
        "started_at": START.isoformat(),
    }


class CredentialTouchedError(AssertionError):
    """A stall test reached the app's key or its token; the call it made needs a stand-in.

    An assertion, not a runtime error, so the adapter's own ``except RuntimeError``
    around a repair cannot swallow it (issue #3703).
    """

    def __init__(self, what: str) -> None:
        super().__init__(f"a stall test reached the GitHub app's {what}; give that call a stand-in")


class Adapter(GitHubAdapter):
    """The real adapter over the stand-in GitHub, keeping the issues it files."""

    def __init__(self, hub: Hub, key: Path) -> None:
        super().__init__(app_id=1, private_key_path=key, repo="owner/repo")
        self.hub = hub
        self.filed: list[BoardIssue] = []
        #: Each time the adapter reached for a credential; a stall test must leave it empty.
        self.touched: list[str] = []

    def _key(self) -> str:
        """Refuse the app's private key: a stall test never signs anything (issue #3703)."""
        self.touched.append("key")
        raise CredentialTouchedError(self.touched[-1])

    def installation_token(self) -> str:
        """Refuse to mint a token: a call that needs one has no stand-in yet (issue #3703)."""
        self.touched.append("token")
        raise CredentialTouchedError(self.touched[-1])

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del body
        return self.hub.one(path) if method == "GET" else {}

    def _api_list(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        del body
        return self.hub.many(path) if method == "GET" else []

    def _run_gh(self, args: object) -> str:
        del args
        return ""

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        self.filed.append(BoardIssue("1700", title, labels=frozenset(labels), body=body))
        return "1700"


class Loop:
    """The loop's merge pass over a stand-in GitHub, with the records it wrote."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, key: Path) -> None:
        self.hub = Hub()
        self.adapter = Adapter(self.hub, key)
        self.events: list[tuple[str, Mapping[str, object]]] = []
        self.patch = monkeypatch
        monkeypatch.setattr(merge_pass, "GitHubAdapter", lambda **_keys: self.adapter)
        monkeypatch.setattr(
            merge_pass, "merge_event_sink", lambda: lambda event, facts: self.events.append((event, facts))
        )
        self.run = merge_pass.loop_merge_pass(
            "owner/repo", gateway_type=GatewayService, delivery_running=lambda _issue: False
        )

    def at(self, minutes: int, **hub: object) -> None:
        """One pass this many minutes after the start, after GitHub changed as given."""
        now = START + timedelta(minutes=minutes)
        for name, value in hub.items():
            setattr(self.hub, name, value)
        if PULL_FIELDS & hub.keys():
            self.hub.updated_at = now
        self.patch.setattr(Clock, "instant", now)
        self.run()

    def flow(self, event: str) -> list[Mapping[str, object]]:
        """The records of one kind this rule wrote."""
        return [facts for name, facts in self.events if name == event and facts["rule"] == RULE]

    def ages(self) -> list[object]:
        """How long each named stall had lasted, in minutes."""
        return [int(str(facts["age_seconds"])) // 60 for facts in self.flow("flow.stalled")]


@pytest.fixture
def loop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Loop:
    """The live merge pass with its key, clock and memory files in the test's hands."""
    key = tmp_path / "app.pem"
    key.write_text("not a key", encoding="utf-8")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    monkeypatch.setattr(stall_watch, "datetime", Clock)
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(core_merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    return Loop(monkeypatch, key)


@pytest.mark.parametrize("checks", [HANGS, NEVER_STARTED, {}], ids=["hangs", "never-started", "none-started"])
def test_unfinished_checks_are_named_once_and_released_once(loop: Loop, checks: dict[str, str]) -> None:
    """One record past the hour with the pull request and its age, and one when the checks finish."""
    loop.at(0, checks=checks)
    loop.at(59)
    assert loop.flow("flow.stalled") == []
    loop.at(61)
    loop.at(90)
    (stall,) = loop.flow("flow.stalled")
    assert (stall["subject"], stall["age_seconds"]) == ("PR #7", 61 * 60)
    assert "tests" in str(stall["check"])
    assert loop.flow("flow.unstalled") == []
    loop.at(92, checks=DONE)
    loop.at(94)
    assert loop.flow("flow.unstalled") == [{"rule": RULE, "subject": "PR #7"}]
    assert loop.ages() == [61]


@pytest.mark.parametrize(
    "hub",
    [
        {"draft": True},
        {"labels": ("needs:human",)},
        {"paths": ("dev-org-specification.md",), "head": "spec"},  # other files come with another head
        {"checks": None},
        {"protection_readable": False},
        {"checks": {**DONE, "extra": "in_progress"}},
    ],
    ids=["draft", "held", "protected", "checks-unread", "required-unread", "only-an-optional-one-runs"],
)
def test_a_draft_held_or_unread_pull_request_is_never_named(loop: Loop, hub: dict[str, object]) -> None:
    """None of them is named after three hours; the same one is, once nothing excuses it."""
    for minutes in (0, 90, 180):
        loop.at(minutes, **hub)
    assert loop.flow("flow.stalled") == []
    plain = Hub()
    loop.at(200, **vars(plain))
    loop.at(261)
    assert loop.ages() == [61]


def test_a_failed_read_neither_ends_the_stall_nor_restarts_the_wait(loop: Loop) -> None:
    """A pass that cannot read the checks keeps what the watch remembers."""
    loop.at(0)
    loop.at(30, checks=None)
    loop.at(61, checks=HANGS)
    loop.at(63, checks=None)
    loop.at(65, checks=HANGS)
    assert loop.ages() == [61]
    assert loop.flow("flow.unstalled") == []


def test_a_new_commit_starts_the_wait_afresh(loop: Loop) -> None:
    """New checks on a new commit get their own hour, and a named stall is not named again."""
    loop.at(0)
    loop.at(50, head="second")
    loop.at(100)
    assert loop.flow("flow.stalled") == []
    loop.at(111)
    loop.at(113, head="third")
    loop.at(180)
    assert loop.ages() == [61]
    assert loop.flow("flow.unstalled") == []


def test_the_stall_files_a_lesson_the_loop_can_take(loop: Loop) -> None:
    """The lesson names files that exist, and the loop's own ready-check and pick accept it."""
    loop.at(0)
    loop.at(61)
    (issue,) = [filed for filed in loop.adapter.filed if RULE in filed.title]
    files = parse_slice(issue.body).expected_files
    assert files
    assert [path for path in files if not (ROOT / path).is_file()] == []
    assert issue.labels == {"prio:1", "ready", "type:delivery"}
    assert slice_reasons(issue, [issue]) == []
    assert pick([issue]) == issue
