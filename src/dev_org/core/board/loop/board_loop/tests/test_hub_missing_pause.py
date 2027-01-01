"""A hub that loses something every delivery needs pauses the loop (DEL-R49, issue #5247)."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.hub_pause import HubPause
from dev_org.entries.commands import work
from dev_org.model.machines import hub_checks
from dev_org.service.hosts import hub_facts
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pytest

    from dev_org.model.board.board import BoardIssue

_WHOLE_HUB = hub_checks.HubFacts(
    git_installed=True,
    app_id_set=True,
    pem_present=True,
    keys_file="keys.env",
    pem_file="app.pem",
    model="",
    key_name=None,
    key_reason=None,
    checks_command="",
    settings_file="settings.toml",
)
_NO_KEY_FILE = replace(_WHOLE_HUB, pem_present=False)
_NO_GIT = replace(_WHOLE_HUB, git_installed=False)

#: The real question, taken before the conftest's ``the_hub_looks_whole`` replaces it.
_ASKED_AT_EACH_LOOK = loop_control.missing_on_the_hub


class _Hub:
    """A loop with three ready issues on a hub whose facts the test changes."""

    def __init__(self) -> None:
        self.facts = _WHOLE_HUB
        self.now = 0.0
        self.started: list[BoardIssue] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        issues = [
            issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in (1, 2, 3)
        ]
        self.loop = BoardLoop(
            fetch=lambda: issues,
            deliver=self.started.append,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )
        self.loop.hub_pause = HubPause(
            lambda: hub_checks.first_missing_for_the_loop(self.facts), clock=lambda: self.now
        )

    def look(self, times: int = 1) -> None:
        self.loop.run(max_cycles=times, sleep=lambda _s: None, interval_s=0)

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for name, payload in self.events if name == kind]


def test_a_missing_check_pauses_once_and_picks_no_issue() -> None:
    """AC1: three ready issues stay untouched, and three looks write one pause."""
    hub = _Hub()
    hub.facts = _NO_KEY_FILE
    hub.look(times=3)
    assert hub.started == []
    # Only the pause is written: no pick, no failed or refused attempt, no retry.
    assert {name for name, _ in hub.events if name.startswith("loop.")} == {"loop.paused"}
    assert hub.named("loop.paused") == [
        {
            "reason": "not_set_up",
            "check": "identity",
            "found": "the key file is missing: app.pem",
            "fix": "give dev-org its id and key in the config folder",
            "resumes": None,
        }
    ]


def test_the_first_look_that_passes_resumes_once_and_picks() -> None:
    """AC2: the same loop goes on by itself inside one run, with no restart."""
    hub = _Hub()
    hub.facts = _NO_KEY_FILE
    seen_while_paused: list[int] = []

    def mend(_seconds: float) -> None:
        seen_while_paused.append(len(hub.started))
        hub.now = 90.0
        hub.facts = _WHOLE_HUB

    hub.loop.run(max_cycles=3, sleep=mend, interval_s=1)
    assert seen_while_paused[0] == 0
    assert hub.named("loop.resumed") == [{"paused_s": 90, "by": "hub_check", "check": "identity"}]
    assert hub.started
    kinds = [name for name, _ in hub.events]
    assert kinds.index("loop.paused") < kinds.index("loop.resumed") < kinds.index("loop.picked")


def test_another_missing_check_is_named_in_the_same_pause() -> None:
    """The pause always names what is missing now, and ends with one resume."""
    hub = _Hub()
    for facts in (_NO_KEY_FILE, _NO_GIT, _WHOLE_HUB):
        hub.facts = facts
        hub.look()
    assert [payload["check"] for payload in hub.named("loop.paused")] == ["identity", "git"]
    assert len(hub.named("loop.resumed")) == 1


def test_the_loop_the_work_command_builds_asks_the_hub_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the work command's own wiring step hands the check in, read afresh at each look."""
    hub = _Hub()
    hub.loop.hub_pause = None
    monkeypatch.setattr(loop_control, "missing_on_the_hub", _ASKED_AT_EACH_LOOK)  # undo the_hub_looks_whole
    monkeypatch.setattr(hub_facts, "read", lambda: hub.facts)
    work.wire_steps(hub.loop, "owner/repo")
    pause = hub.loop.hub_pause
    assert pause is not None
    assert not pause.holds(hub.loop.on_event)
    hub.facts = _NO_GIT
    assert pause.holds(hub.loop.on_event)
    assert hub.named("loop.paused")[0]["check"] == "git"


def test_a_work_loop_in_a_test_never_pauses_on_the_empty_config() -> None:
    """The conftest's whole hub reaches the work command's wiring, so other loop tests still pick."""
    hub = _Hub()
    hub.loop.hub_pause = None
    work.wire_steps(hub.loop, "owner/repo")
    pause = hub.loop.hub_pause
    assert pause is not None
    assert not pause.holds(hub.loop.on_event)
    assert hub.named("loop.paused") == []
