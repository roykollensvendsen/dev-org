"""A refused session lookup names the refused role and a role that may read (issue #5785).

Every role may read a session inside its own project, so a role is refused
when it is held in another project, or when no issued token proves the caller.
The tests run the real ``dev-org session`` command line over a log double.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.entries.cli.cli_shell import Exit
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import session_history_wiring, steer

TASK = "t-GH-5785"


class _Transcripts:
    """An engine store double that holds one session with one message."""

    def session_exists(self, _session_id: str) -> bool:
        return True

    def session_title(self, _session_id: str) -> str | None:
        return "GH-5785"

    def messages(self, _session_id: str) -> list[dict[str, object]]:
        return [{"id": "m1", "type": "user", "data": '{"text": "the mandate"}'}]

    def parts(self, _session_id: str) -> list[dict[str, object]]:
        return []


@pytest.fixture(autouse=True)
def _proven_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    """``roy`` holds an issued token, and the log holds one session, in project ``p-1``."""
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_started()])
    monkeypatch.setattr(session_history_wiring, "opencode_session_store", _Transcripts)


def _started() -> Event:
    now = datetime.now(UTC)
    return Event(
        id="ev-5785",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id=TASK,
        source="acp",
        occurred_at=now,
        recorded_at=now,
        payload={"engine_session_id": "ses_5785"},
    )


def _run(capsys: pytest.CaptureFixture[str], *, role: str, project: str) -> tuple[int, str, str]:
    """Run ``dev-org session --task`` as ``roy`` with the given role and project."""
    capsys.readouterr()
    who = ["--actor", "roy", "--org", "o-1", "--project", project, "--role", role]
    code = cli.main(["session", "--task", TASK, *who])
    shown = capsys.readouterr()
    return code, shown.out, shown.err


def _line(err: str, label: str) -> str:
    """The one stderr line that starts with ``label``."""
    found = [line for line in err.splitlines() if line.strip().startswith(label)]
    assert len(found) == 1, err
    return found[0]


@pytest.mark.parametrize("role", ["observer", "operator", "owner"])
def test_a_refused_role_gets_a_short_error_on_stderr_and_exit_4(
    role: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """At most three lines on stderr, nothing on stdout, and exit 4."""
    code, out, err = _run(capsys, role=role, project="p-other")
    assert (code, out) == (Exit.NOT_ALLOWED, "")
    assert err.startswith("error: you may not read")
    assert len(err.splitlines()) <= 3


@pytest.mark.parametrize("role", ["approver", "worker"])
@pytest.mark.parametrize("proven", [True, False], ids=["other-project", "unproven"])
def test_the_refusal_names_the_refused_role_and_a_role_that_may_read(
    role: str, *, proven: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``why:`` names the caller's own role, and ``next:`` names one that may read."""
    if not proven:
        monkeypatch.delenv(issued_tokens.OPERATOR_ENV)
    code, _out, err = _run(capsys, role=role, project="p-other" if proven else "p-1")
    assert code == Exit.NOT_ALLOWED
    assert f"role {role} " in _line(err, "why:")
    assert "operator" in _line(err, "next:")


@pytest.mark.parametrize("role", ["observer", "operator"])
def test_the_roles_the_refusal_suggests_can_read_the_session(
    role: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Following the ``next:`` line works: the named role reads it in the task's own project."""
    _code, _out, err = _run(capsys, role="worker", project="p-other")
    assert role in _line(err, "next:")
    code, out, _err = _run(capsys, role=role, project="p-1")
    assert code == Exit.OK
    assert "the mandate" in out


@pytest.mark.parametrize(
    ("events", "project", "expected"),
    [
        ([], "p-1", Exit.OK),
        (None, "p-1", Exit.UNREACHABLE),
        ([_started()], "p-other", Exit.NOT_ALLOWED),
    ],
    ids=["nothing", "unreadable", "refused"],
)
def test_nothing_unreadable_and_refused_keep_their_own_exit_codes(
    events: list[Event] | None,
    project: str,
    expected: Exit,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Nothing recorded is exit 0 on stdout; the other two are errors on stderr, exit 3 and 4."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: events)
    code, out, err = _run(capsys, role="operator", project=project)
    assert code == expected
    assert bool(out) is (expected == Exit.OK)
    assert bool(err) is (expected != Exit.OK)
