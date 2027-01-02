"""What ``dev-org steer`` answers, refuses and records, word for word (issue #2880).

The command writes into a live engine session, so its refusals, their order
and the evidence it leaves are pinned through the real command line.
"""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.adapters.agents.quality_python import complexity
from dev_org.adapters.agents.session_steer import SteerError
from dev_org.entries.commands import steer as steer_command
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import steer
from dev_org.service.loop import cli_errors

TASK = "t-GH-2880"
TEXT = "Please check the failing test."
HELP_HINT = "dev-org steer --help"
OPERATOR_HINT = "on the hub, run this as the operator"


@dataclass
class Engine:
    """The engine and the log behind the command: what is kept there, and what reached them."""

    events: list[Event] = field(default_factory=list)
    sent: list[tuple[str, str]] = field(default_factory=list)
    evidence: list[Event] = field(default_factory=list)
    gated: list[str] = field(default_factory=list)
    down: bool = False

    def steer(self, *, session_id: str, text: str) -> str:
        """Take the text and answer a receipt, unless the engine is down."""
        if self.down:
            reason = "connection refused"
            raise SteerError(reason)
        self.sent.append((session_id, text))
        return "msg-1"


def _started(session_id: str, attempt_id: str) -> Event:
    """One attempt's recorded engine session, in project ``p-1``."""
    now = datetime.now(UTC)
    return Event(
        id=f"ev-{session_id}",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id=TASK,
        attempt_id=attempt_id,
        source="acp",
        occurred_at=now,
        recorded_at=now,
        payload={"engine_session_id": session_id},
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    """A task with two attempts, a proven operator ``roy``, and an engine that records what it gets."""
    double = Engine(events=[_started("ses-old", "a-1"), _started("ses-new", "a-2")])
    token = issued_tokens.issue("session", "ses-roy", actor_id="roy")
    # The operator types this command; a delivery's own checks run inside a marked engine session.
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, token)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", double.gated.append)
    monkeypatch.setattr(steer, "SessionSteer", lambda: double)
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: double.events)
    monkeypatch.setattr(steer, "_append_steer_event", double.evidence.append)
    return double


def _run(capsys: pytest.CaptureFixture[str], **changed: str) -> tuple[int, str, str]:
    """The exit code, stdout and stderr of one ``dev-org steer`` call; ``changed`` replaces options."""
    options = {"task": TASK, "text": TEXT, "actor": "roy", "org": "o-1", "project": "p-1", **changed}
    words = [word for name, value in options.items() for word in (f"--{name}", value)]
    capsys.readouterr()
    code = cli.main(["steer", *words])
    shown = capsys.readouterr()
    return code, shown.out, shown.err


def _refusal(message: str, why: str, next_step: str) -> str:
    """The lines a refusal prints on stderr."""
    reason = f"  why:  {why}\n" if why else ""
    return f"error: {message}\n{reason}  next: {next_step}\n"


@dataclass(frozen=True)
class Refused:
    """One refused call: the options that differ, the exit code and the words."""

    name: str
    changed: dict[str, str]
    code: int
    words: str


_OUTSIDE = _refusal(
    f"you may not steer {TASK}",
    "caller roy is outside the project scope of the task",
    OPERATOR_HINT,
)

REFUSALS = (
    Refused("missing task", {"task": ""}, 2, _refusal("steer needs a task", "", HELP_HINT)),
    Refused("outside the project", {"project": "p-9"}, 4, _OUTSIDE),
    Refused("outside is told before read-only", {"project": "p-9", "role": "observer"}, 4, _OUTSIDE),
    Refused(
        "read-only role",
        {"role": "observer"},
        4,
        _refusal(
            f"you may not steer {TASK}",
            "role observer is read-only",
            "ask an operator or worker role to steer",
        ),
    ),
)


@pytest.mark.parametrize("case", REFUSALS, ids=lambda case: case.name)
def test_each_steer_refusal_keeps_its_words_and_sends_nothing(
    engine: Engine, capsys: pytest.CaptureFixture[str], case: Refused
) -> None:
    """A refused caller gets the same words and exit code, and no text reaches the engine or the log."""
    assert _run(capsys, **case.changed) == (case.code, "", case.words)
    assert (engine.sent, engine.evidence) == ([], [])


def test_the_mandate_is_checked_before_the_log_is_read(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A context without the mandate is refused first, so it learns nothing about the task."""
    read: list[str] = []

    def refuse(command: str) -> None:
        message = f"no mandate for {command}"
        raise cli_errors.not_allowed(message, next_step="dev-org --help")

    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", refuse)
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: read.append("log"))

    refusal = _refusal("no mandate for steer", "", "dev-org --help")
    assert _run(capsys) == (4, "", refusal)
    assert (read, engine.sent, engine.evidence) == ([], [], [])


def test_steer_reports_the_same_outcome_and_evidence(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A delivery is told and stored; a task with no session and a dead engine store nothing."""
    assert _run(capsys, attempt="a-1") == (0, "delivered to ses-old (message msg-1).\n", "")
    assert engine.gated == ["steer"]
    assert engine.sent == [("ses-old", TEXT)]
    receipt = {"actor_id": "roy", "role": "operator", "session_id": "ses-old", "message_id": "msg-1"}
    where = ("o-1", "p-1", TASK, "a-1", "steer")
    kept = [
        (e.event_type, (e.organization_id, e.project_id, e.task_id, e.attempt_id, e.source), e.payload)
        for e in engine.evidence
    ]
    assert kept == [("steer.admitted", where, receipt), ("steer.consumed", where, receipt)]

    assert _run(capsys) == (0, "delivered to ses-new (message msg-1).\n", "")
    engine.sent.clear()
    engine.evidence.clear()

    engine.down = True
    unreachable = _refusal(
        "the engine could not be reached", "connection refused", f"dev-org session --task {TASK}"
    )
    assert _run(capsys) == (3, "", unreachable)
    assert (engine.sent, engine.evidence) == ([], [])


NO_SESSION_WHY = "no delivery of it has started an engine session, so nothing was sent"


@pytest.mark.parametrize(
    ("changed", "what"),
    [
        ({"attempt": "a-9"}, f"attempt a-9 of task {TASK}"),
        # Told even to a caller nobody has verified: no session is checked before the caller.
        ({"task": "t-none", "actor": ""}, "task t-none"),
    ],
    ids=["named attempt", "task"],
)
def test_steering_with_no_session_is_refused_with_exit_1_and_sends_nothing(
    engine: Engine, capsys: pytest.CaptureFixture[str], changed: dict[str, str], what: str
) -> None:
    """No recorded session is exit 1, an error on stderr with a ``next:`` line, and nothing sent or kept."""
    refusal = _refusal(f"no engine session is recorded for {what}", NO_SESSION_WHY, "dev-org status")

    assert _run(capsys, **changed) == (1, "", refusal)
    assert (engine.sent, engine.evidence) == ([], [])


def test_the_next_line_of_the_no_session_refusal_parses_as_printed() -> None:
    """The ``next:`` command of the refusal is one the real parser takes as it stands."""
    next_step = steer_command.no_session(TASK, "").next or ""
    argv = next_step.split()[1:]

    assert next_step.startswith("dev-org ")
    assert cli.build_parser().parse_args(argv).command == argv[0]


def test_the_steer_command_stays_in_small_steps() -> None:
    """The checks and the send stand apart, each at complexity ten or less, with no lint limit off."""
    source = pathlib.Path(steer_command.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]

    assert {"steer", "_permitted_scope", "_send"} <= {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
    assert "noqa" not in source
