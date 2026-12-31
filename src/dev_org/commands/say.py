"""The ``say`` command: send the operator's words into a running delivery.

``dev-org say <issue> "<your words>"`` is the new name of ``steer`` (CLI-R1):
the operator types the issue, never a task id, and the words after it. The
checks and the sending are the steering module's, the same ones ``steer``
uses. Afterwards the command says what was done and when, shows the issue
in its new state and reads the words back (CLI-R25). The words are no sign
of life, so the issue's ``seen`` stays as it was.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view
from dev_org import steer as _steer
from dev_org.cli_shell import Exit, issue_arg, text_arg
from dev_org.commands import privilege
from dev_org.commands import steer as _steer_command

if TYPE_CHECKING:
    import argparse

    from dev_org.identity import PrincipalContext


def _now() -> datetime:
    """The moment the words are sent, in the operator's own time."""
    return datetime.now().astimezone()


def _session_record(task_id: str) -> dict[str, object] | None:
    """The newest engine session recorded for the task, or None."""
    return _steer._session_record_for_task(task_id, None)


def _permitted(args: argparse.Namespace, record: dict[str, object], task_id: str) -> PrincipalContext:
    """The caller's verified scope, once it may steer the task; raise when refused."""
    return _steer_command._permitted_scope(args, record, task_id)


def _send(session_id: str, text: str, task_id: str) -> str:
    """Send the words to the engine session and return its receipt."""
    return _steer_command._send(session_id, text, task_id)


def _record(record: dict[str, object], scope: PrincipalContext, message_id: str, task_id: str) -> None:
    """Leave the steer's evidence in the durable log, never the words themselves."""
    _steer._record_steer_evidence(record, scope=scope, message_id=message_id, task_id=task_id, attempt_id="")


def _after(number: str) -> list[str]:
    """The issue's two lines in its new state (CLI-R10)."""
    from dev_org.commands import status as _status  # noqa: PLC0415 - the overview is heavy to import

    return _status.after_change(number).lines


def result_line(now: datetime, number: str) -> str:
    """Line one: what was done and when, with the zone once (CLI-R25)."""
    when = f"{cli_view.clock(now)} {cli_view.zone_name(now)}".strip()
    return f"said to #{number} at {when}"


def said_lines(now: datetime, number: str, text: str) -> list[str]:
    """What ``say`` prints once the words are sent: done, the issue, the words read back."""
    return [result_line(now, number), *_after(number), "  the session has your words:", f'  "{text}"']


def say(args: argparse.Namespace) -> int:
    """Send words into the running delivery of one issue (CLI-R1, CLI-R25).

    ``dev-org say 13 "Keep the currency symbol."`` sends the words to the
    engine session working on issue 13. An issue with no session recorded
    is refused with exit 1, and ``--dry-run`` names where the words would
    go and sends nothing.
    """
    number = str(issue_arg(getattr(args, "issue", "") or None, command="say"))
    text = text_arg(list(getattr(args, "words", [])), command="say", noun="words")
    task_id = f"t-GH-{number}"
    privilege.gate_privileged("say")
    record = _session_record(task_id)
    if not record or not record.get("session_id"):
        raise _steer_command.no_session(task_id, "")
    scope = _permitted(args, record, task_id)
    if getattr(args, "dry_run", False):
        cli_shell.result(f"would say to #{number}: {text}")
        cli_shell.result("nothing was said")
        return int(Exit.OK)
    now = _now()
    message_id = _send(str(record["session_id"]), text, task_id)
    _record(record, scope, message_id, task_id)
    if getattr(args, "json", False):
        cli_shell.json_result(_document(now, number, message_id))
        return int(Exit.OK)
    for line in said_lines(now, number, text):
        cli_shell.result(line)
    return int(Exit.OK)


def _document(now: datetime, number: str, message_id: str) -> dict[str, object]:
    """The ``dev-org.result.v1`` object a script reads instead of the lines."""
    return {
        "schema": "dev-org.result.v1",
        "command": "say",
        "issue": int(number),
        "done": True,
        "dry_run": False,
        "at": now.astimezone(UTC).isoformat(),
        "line": result_line(now, number),
        "message_id": message_id,
    }


__all__ = ["said_lines", "say"]
