"""A hub check that fails while the loop runs pauses the loop (DEL-R49, issue #5847).

The look asks the hub checks before it picks; an attempt asks the model an
engine needs as well. Either one failing pauses the loop under that check's
name, and no ready issue is refused or charged an attempt for it.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.hub_pause import HubPause
from dev_org.core.observe.log.log import LogRecord
from dev_org.entries.commands import work
from dev_org.model.contracts.delivery_error import DeliveryRefusedError
from dev_org.model.machines import hub_checks
from dev_org.service.hosts import hub_facts
from dev_org.service.journal.sinks.records import log_record_for

if TYPE_CHECKING:
    import pytest

    from dev_org.model.board.board import BoardIssue

_WHOLE_HUB = hub_checks.HubFacts(
    git_installed=True,
    app_id_set=True,
    pem_present=True,
    keys_file="keys.env",
    pem_file="app.pem",
    model="openrouter/some-model",
    key_name=None,
    key_reason=None,
    checks_command="",
    settings_file="settings.toml",
)
_NO_GIT = replace(_WHOLE_HUB, git_installed=False)
_NO_MODEL_KEY = replace(_WHOLE_HUB, key_name="OPENROUTER_API_KEY", key_reason="the key is not set")

#: What an issue's failure leaves behind when it is refused or charged.
_CHARGED = {"loop.failed", "loop.parked", "loop.retry", "loop.picked"}


def _model_refusal(external_id: str) -> DeliveryRefusedError:
    """The refusal an attempt makes when the engine's model key is unusable."""
    return DeliveryRefusedError(
        error=f"{external_id} was not delivered: no engine key is set",
        why="the key is not set",
        next="add OPENROUTER_API_KEY=<sk-openrouter-...> to keys.env",
        external_id=external_id,
        hub_check="model",
    )


class _Loop(BoardLoop):
    """The real loop, with what it charged and holds readable by the test."""

    def charged(self) -> dict[str, int]:
        """The failed attempts the loop counted against each issue."""
        return dict(self._failed_attempts)

    def holds_started(self, external_id: str) -> bool:
        """Whether the issue is kept as started, so this run never picks it again."""
        return external_id in self._started

    def running(self, number: int, files: frozenset[str]) -> None:
        """Pretend issue ``number`` runs a delivery that holds ``files``."""
        self._running_issues = [number]
        self._running_files = [files]


def _three_ready() -> list[BoardIssue]:
    return [issue(n, labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in ("1", "2", "3")]


class _Hub:
    """A loop with ready issues on a hub whose facts the test changes."""

    def __init__(self, ready: list[BoardIssue] | None = None, *, lanes: int = 2) -> None:
        self.facts = _WHOLE_HUB
        self.now = 0.0
        self.attempts: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        board = ready if ready is not None else _three_ready()
        self.loop = _Loop(
            fetch=lambda: board,
            deliver=self._deliver,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            max_concurrent=lanes,
        )
        self.loop.hub_pause = HubPause(
            lambda: hub_checks.first_missing_for_the_loop(self.facts),
            clock=lambda: self.now,
            recheck=lambda name: hub_checks.missing_named(self.facts, name),
        )

    def _deliver(self, chosen: object) -> None:
        external_id = str(getattr(chosen, "external_id", ""))
        self.attempts.append(external_id)
        if hub_checks.missing_named(self.facts, "model") is not None:
            raise _model_refusal(external_id)

    def look(self, times: int = 1) -> None:
        self.loop.run(max_cycles=times, sleep=lambda _s: None, interval_s=0)

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for name, payload in self.events if name == kind]

    def kinds(self) -> set[str]:
        return {name for name, _ in self.events}


def test_a_check_that_fails_at_the_next_look_pauses_and_charges_no_issue() -> None:
    """AC1: three ready issues, a check failing at the next look: a pause named for it, nothing else."""
    hub = _Hub()
    hub.facts = _NO_GIT
    hub.look(times=3)
    assert hub.attempts == []
    assert hub.kinds() & _CHARGED == set()
    assert [payload["check"] for payload in hub.named("loop.paused")] == ["git"]
    assert hub.loop.charged() == {}


def test_an_attempt_refused_on_the_model_pauses_and_gives_the_issue_back() -> None:
    """AC1: a check only the attempt asks pauses too; the issue is neither refused nor charged.

    One lane, so the refusal is known before the lane frees: no second issue is tried.
    """
    hub = _Hub(lanes=1)
    hub.facts = _NO_MODEL_KEY
    hub.look(times=3)
    assert len(hub.attempts) == 1  # the first attempt finds the gap; no second issue is tried
    assert hub.kinds() & {"loop.failed", "loop.parked", "loop.retry"} == set()
    (paused,) = hub.named("loop.paused")
    assert paused["check"] == "model"
    assert paused["found"] == "the key is not set"
    assert hub.loop.charged() == {}
    assert not hub.loop.holds_started(hub.attempts[0])


def test_two_lanes_refused_at_once_write_one_pause_and_charge_neither() -> None:
    """AC1 on two lanes: both may start before either is refused; one pause, nothing charged."""
    hub = _Hub(lanes=2)
    hub.facts = _NO_MODEL_KEY
    hub.look(times=3)
    assert 1 <= len(hub.attempts) <= 2  # only the lanes of the first look, never a later one
    assert hub.kinds() & {"loop.failed", "loop.parked", "loop.retry"} == set()
    assert [payload["check"] for payload in hub.named("loop.paused")] == ["model"]
    assert hub.loop.charged() == {}


def test_the_loop_resumes_when_the_check_passes_and_logs_one_line() -> None:
    """AC2: the first look on which the check passes resumes the loop and picks again."""
    hub = _Hub(lanes=1)
    hub.facts = _NO_MODEL_KEY
    hub.look(times=2)
    hub.now = 120.0
    hub.facts = _WHOLE_HUB
    hub.look(times=2)
    assert hub.named("loop.resumed") == [{"paused_s": 120, "by": "hub_check", "check": "model"}]
    logged = [log_record_for({"event_type": kind, "payload": payload}) for kind, payload in hub.events]
    resumed = [line for line in logged if isinstance(line, LogRecord) and line.event_type == "loop.resumed"]
    assert len(resumed) == 1
    assert dict(resumed[0].payload) == {"paused_s": 120, "by": "hub_check"}
    assert len(hub.attempts) > 1  # the issue given back is tried again, uncharged


def test_files_another_issue_holds_hold_only_that_issue() -> None:
    """AC3: a running issue's files hold the issue that shares them; the loop does not pause."""
    shares = issue("12", labels=("prio:1",), body="## Expected files\n- src/a.py\n")
    apart = issue("13", labels=("prio:2",), body="## Expected files\n- src/b.py\n")
    hub = _Hub([shares, apart])
    hub.loop.running(11, frozenset({"src/a.py"}))
    hub.look()
    assert hub.attempts == ["13"]
    assert hub.named("loop.paused") == []


def test_a_hub_refusal_names_its_check() -> None:
    """The refusal an attempt makes on a missing hub check carries the check's name to the loop."""
    refusal = hub_facts.refused_attempt("GH-1", lambda _record: None, _NO_GIT, needs_model=False)
    assert refusal is not None
    assert refusal.hub_check == "git"


def test_the_work_command_asks_the_refused_check_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pause the work command wires asks the model check afresh, and lets go once it passes."""
    hub = _Hub()
    hub.loop.hub_pause = None
    monkeypatch.setattr(hub_facts, "read", lambda: hub.facts)
    work.wire_steps(hub.loop, "owner/repo")
    pause = hub.loop.hub_pause
    assert pause is not None
    hub.facts = _NO_MODEL_KEY
    pause.refused(hub_checks.Check("model", "MISSING", "the key is not set"), hub.loop.on_event)
    assert pause.holds(hub.loop.on_event)
    hub.facts = _WHOLE_HUB
    assert not pause.holds(hub.loop.on_event)
    assert [payload["check"] for payload in hub.named("loop.resumed")] == ["model"]
