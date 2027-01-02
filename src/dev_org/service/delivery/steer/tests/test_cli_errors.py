"""A read the caller may not make is its own answer: exit 4 on stderr (issue #5711).

CLI-R8 keeps three answers apart: "there is nothing" (exit 0), "it could not
be read" (exit 3) and "you may not read it" (exit 4). A refused read names the
access level that refused it on its ``why:`` line and what would allow it on
its ``next:`` line (CLI-R7). ``dev-org session --task`` runs its whole read
path here, with only the durable log replaced by a list.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import steer
from dev_org.service.loop.cli_errors import Code, Exit, read_refused

TASK = "t-GH-5711"
ARGV = ["session", "--task", TASK, "--actor", "roy", "--org", "o-1", "--project", "p-1"]


@pytest.fixture(autouse=True)
def _operator_proven(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator ``roy`` holds an issued token, so the typed actor is proven."""
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))


def _started_in(project_id: str) -> Event:
    """The task's ``session.started`` event, recorded in ``project_id``."""
    now = datetime.now(UTC)
    return Event(
        id="ev-5711",
        event_type="session.started",
        organization_id="o-1",
        project_id=project_id,
        task_id=TASK,
        source="acp",
        occurred_at=now,
        recorded_at=now,
        payload={"engine_session_id": "ses_5711"},
    )


def _run(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = cli.main(argv)
    shown = capsys.readouterr()
    return code, shown.out, shown.err


def _line(err: str, label: str) -> str:
    """The text of the one stderr line that starts with ``label``."""
    found = [line.split(":", 1)[1].strip() for line in err.splitlines() if line.strip().startswith(label)]
    assert len(found) == 1, err
    return found[0]


def test_a_refused_read_is_exit_4_naming_the_level_and_what_allows_it() -> None:
    """Exit 4 and the not-allowed code, the level on ``why`` and the way through on ``next``."""
    error = read_refused(
        "the log", level="project scope", reason="p-1 does not cover it", allow="pass --project"
    )
    assert (error.exit, error.code) == (Exit.NOT_ALLOWED, Code.NOT_ALLOWED)
    assert error.message == "you may not read the log"
    assert error.why == "project scope check: p-1 does not cover it"
    assert error.next == "pass --project"


@pytest.mark.parametrize(
    ("events", "expected"),
    [([], Exit.OK), (None, Exit.UNREACHABLE), ([_started_in("p-other")], Exit.NOT_ALLOWED)],
    ids=["nothing", "unreadable", "refused"],
)
def test_session_task_gives_each_of_the_three_answers_its_own_exit_code(
    events: list[Event] | None,
    expected: Exit,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Nothing is exit 0, an unreadable log exit 3, and a refused read exit 4."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: events)
    code, _out, _err = _run(capsys, ARGV)
    assert code == expected


def test_session_task_outside_the_project_prints_three_lines_on_stderr_and_exits_4(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal is at most three stderr lines naming the project scope, and nothing on stdout."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_started_in("p-other")])
    code, out, err = _run(capsys, ARGV)
    assert (code, out) == (Exit.NOT_ALLOWED, "")
    assert len(err.splitlines()) <= 3
    assert _line(err, "error:") == f"you may not read the transcript of {TASK}"
    assert _line(err, "why:").startswith("project scope check")
    assert "--project" in _line(err, "next:")


def test_session_task_with_an_unproven_actor_names_the_identity_level(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An actor with no issued token is refused at the identity level, and told to prove the actor."""
    monkeypatch.delenv(issued_tokens.OPERATOR_ENV)
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_started_in("p-1")])
    code, out, err = _run(capsys, ARGV)
    assert (code, out) == (Exit.NOT_ALLOWED, "")
    assert len(err.splitlines()) <= 3
    assert _line(err, "why:").startswith("identity check")
    assert "--actor" in _line(err, "next:")
