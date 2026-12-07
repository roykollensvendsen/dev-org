"""The ``transcript`` command: what the engine said and did (CLI-R23).

The newest five entries of the newest attempt, oldest first, under a header
that says whose account it is. No password, token, key or connection string
is ever shown: each stands as ``[REDACTED]``. No environment variable's
value, no file's content and no other project's transcript appears. ``--all``
prints every entry of the attempt and adds the engine's private reasoning,
which the header's count leaves out.

The engine's own session store is read read-only (ADR-DEV-015), the same
surface ``session`` reads; this command adds the attempt's entries, the
header and the redaction the page requires.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from dev_org import cli_shell, cli_view, service
from dev_org.agents.session_history import redact

if TYPE_CHECKING:
    import argparse

    from dev_org.agents.session_history import Store

#: How many entries the page shows without ``--all``.
NEWEST = 5

#: The kinds of entry, and the word each is shown with.
_KIND = {"asked": "asked", "says": "says", "does": "does", "you": "you", "thinks": "thinks"}

#: An environment assignment in a command line: ``NAME=value``.
_ENV_ASSIGNMENT = re.compile(r"\b([A-Z_][A-Z0-9_]*)=(\S+)")

#: Keys whose value is a whole file's content, never shown in a transcript.
_FILE_KEYS = frozenset({"content", "file_text", "text"})


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _session_record(task_id: str) -> dict[str, object] | None:
    """The newest recorded engine session of a task, from the durable log."""
    return service._session_record_for_task(task_id)


def _history_store() -> Store:
    """The engine's read-only session store."""
    return service.opencode_session_store()


def _title(number: str, repo: str) -> str:
    """The issue's title from the board; a plain fallback when it is lost."""
    try:
        for issue in service._fetch_open_issues(repo):
            if issue.external_id == number:
                return issue.title
    except Exception:  # noqa: BLE001 - the transcript does not depend on the board
        return f"issue {number}"
    return f"issue {number}"


def _time_of(data: dict[str, Any]) -> datetime | None:
    """The moment a message or part carries, in its own ``time`` object."""
    time = data.get("time")
    if not isinstance(time, dict):
        return None
    for key in ("created", "start", "updated"):
        value = time.get(key)
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value) / 1000, tz=UTC).astimezone()
    return None


def _load(raw: object) -> dict[str, Any]:
    """One message/part's JSON data as a mapping, empty when malformed."""
    if not isinstance(raw, str):
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _redact_env(text: str) -> str:
    """Mask the value of every environment assignment, keeping the name."""
    return _ENV_ASSIGNMENT.sub(r"\1=[REDACTED]", text)


def _summary(value: object) -> str:
    """A short, readable summary of a tool input (one line, cut later)."""
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return _redact_env(cast("str", redact(text)))


def _tool_text(name: str, state: object) -> str:
    """What a tool call did: its name and a redacted input summary."""
    input_value = state.get("input") if isinstance(state, dict) else None
    if isinstance(input_value, dict):
        safe = {key: ("[REDACTED]" if key in _FILE_KEYS else value) for key, value in input_value.items()}
        return f"{name} {_summary(safe)}".strip()
    return name


def _entries(store: Store, session_id: str) -> list[tuple[datetime | None, str, str]]:  # noqa: C901
    """Every entry of one session: time, kind and text, oldest first."""
    by_message: dict[str, list[dict[str, object]]] = {}
    for part in store.parts(session_id):
        by_message.setdefault(str(part.get("message_id") or ""), []).append(part)
    entries: list[tuple[datetime | None, str, str]] = []
    for message in store.messages(session_id):
        data = _load(message.get("data"))
        kind = str(message.get("type") or "")
        when = _time_of(data)
        message_id = str(message.get("id") or "")
        if kind == "user":
            text = data.get("text")
            if isinstance(text, str) and text.strip():
                entries.append((when, "asked", _redact_env(cast("str", redact(text.strip())))))
        elif kind == "assistant":
            for part in by_message.get(message_id, []):
                part_data = _load(part.get("data"))
                part_time = _time_of(part_data) or when
                ptype = str(part.get("type") or "")
                if ptype == "text":
                    text = part_data.get("text")
                    if isinstance(text, str) and text.strip():
                        entries.append((part_time, "says", _redact_env(cast("str", redact(text.strip())))))
                elif ptype == "reasoning":
                    text = part_data.get("text")
                    if isinstance(text, str) and text.strip():
                        entries.append((part_time, "thinks", _redact_env(cast("str", redact(text.strip())))))
                elif ptype == "tool":
                    name = str(part_data.get("name") or "tool")
                    entries.append((part_time, "does", _tool_text(name, part_data.get("state"))))
    return entries


def _header(  # noqa: PLR0913 - the header names every fact it prints
    number: str, title: str, repo: str, now: datetime, count: int, *, all_: bool
) -> list[str]:
    """The header: whose account it is, and how many entries there are."""
    lines = [
        f"{cli_view.mark('running')} #{number} {title}",
        cli_view.read_line(repo, now),
        "the newest attempt, as the engine tells it",
    ]
    if all_:
        lines.append(f"all {count} entries")
    else:
        lines.append(f"the last {min(count, NEWEST)} of {count} entries; for all of them:")
        lines.append(f"  dev-org transcript {number} --all")
    return lines


def _entry_lines(when: datetime | None, kind: str, text: str, width: int) -> list[str]:
    """One entry: its time, kind and text, wrapped under the text."""
    clock = cli_view.clock(when) if when is not None else "--:--"
    prefix = f"{clock} {_KIND.get(kind, kind):<5} "
    wrapped = cli_view.wrap(text, max(width - len(prefix), 1)) or [""]
    return [prefix + wrapped[0], *[f"{'':<{len(prefix)}}{line}" for line in wrapped[1:]]]


def transcript(args: argparse.Namespace) -> int:
    """Print the newest attempt's transcript, redacted and bounded (CLI-R23).

    ``dev-org transcript <issue>`` prints the newest five entries of the
    newest attempt, oldest first, under a header that says whose account it
    is. ``--all`` prints every entry and adds the engine's private reasoning.
    Secrets stand as ``[REDACTED]``; no environment value, file content or
    other project's transcript is shown.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", "") or None, command="transcript"))
    all_ = bool(getattr(args, "all", False))
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    now = _now()
    task_id = f"t-GH-{number}"
    record = _session_record(task_id)
    if not record:
        # A board task may be named after its bare number as well.
        task_id = f"t-{number}"
        record = _session_record(task_id)
    if not record or not record.get("session_id"):
        cli_shell.result(f"no engine session recorded for task {task_id}.")
        return 0
    if not service.transcript_supported(str(record["engine"])):
        raise cli_shell.unreachable(
            "the transcript cannot be read",
            why=f"engine {record['engine']} has no transcript surface here",
            next_step=f"dev-org transcript {number}",
        )
    title = _title(number, repo)
    store = _history_store()
    entries = _entries(store, str(record["session_id"]))
    visible = entries if all_ else [entry for entry in entries if entry[1] != "thinks"]
    shown = visible if all_ else visible[-NEWEST:]
    width = cli_view.view_width()
    lines = _header(number, title, repo, now, len(visible), all_=all_)
    lines.append("")
    for when, kind, text in shown:
        lines.extend(_entry_lines(when, kind, text, width))
    for line in lines:
        cli_shell.result(line)
    return 0


__all__ = ["transcript"]
