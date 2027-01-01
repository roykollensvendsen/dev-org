"""Wire the flow response into the loop (issue #1149).

The loop's flow watch writes ``flow.rate_dropped`` through an event sink.
:func:`responding_sink` wraps that sink so a fall also runs the flow
response: the board is the one the command line hands in as
:class:`FlowLessonParts`, and an unexplained fall starts one Claude Code
session in print mode with the playbook brief. Choosing the engine is this
seam's job, never the core's (ADR-DEV-012); choosing the board adapter is the
command line's (issue #3322).
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.delivery.failures.issue_diagnosis import IssueBoard, IssueDiagnosis
from dev_org.core.observe.flow.flow.rate import DROPPED, RECENT
from dev_org.core.observe.flow.flow.response import FlowResponse
from dev_org.entries.commands.diagnose import LOOKBACK, last_words
from dev_org.foundation.state import forms
from dev_org.foundation.state.trace_records.trace import records_naming
from dev_org.foundation.state.trace_records.trace_window import read_trace_since
from dev_org.service.delivery import session_history_wiring

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class FlowLessonParts:
    """The ready parts the flow response needs, built where the program is put together (issue #3322).

    ``board`` opens the board lessons are filed on for a repository, or gives
    ``None`` when the GitHub App id or key is missing.
    """

    board: Callable[[str], IssueBoard | None]


def start_investigation(brief: str, *, cwd: Path | None = None) -> None:
    """Start one Claude Code session on the brief, detached, its output in the log folder.

    The brief goes in on standard input and stays beside the log, so the
    session's command line holds no text from the trace.
    """
    if shutil.which("claude") is None:
        return
    stem = forms.log_dir() / f"flow-investigation-{datetime.now(UTC):%Y%m%dT%H%M%S}"
    stem.parent.mkdir(parents=True, exist_ok=True)
    brief_file = stem.with_suffix(".brief.md")
    brief_file.write_text(brief, encoding="utf-8")
    with (
        stem.with_suffix(".log").open("w", encoding="utf-8") as out,
        brief_file.open(encoding="utf-8") as into,
    ):
        subprocess.Popen(
            ["/usr/bin/env", "claude", "-p"],
            cwd=cwd or Path.cwd(),
            stdout=out,
            stderr=subprocess.STDOUT,
            stdin=into,
            start_new_session=True,
        )


def responding_sink(
    emit: Callable[[str, dict[str, object]], None], repo: str, trace: Path, parts: FlowLessonParts
) -> Callable[[str, dict[str, object]], None]:
    """The event sink, plus the flow response on each ``flow.rate_dropped``."""
    response: list[FlowResponse] = []

    def sink(kind: str, payload: dict[str, object]) -> None:
        emit(kind, payload)
        if kind != DROPPED:
            return
        try:
            if not response:
                response.append(_response(repo, trace, parts))
            answer = response[0].on_event(kind, payload, datetime.now(UTC))
            for event, facts in answer.lesson_events() if answer else []:
                emit(event, facts)
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            emit("flow.response_failed", {"error": str(error)[:300]})

    return sink


def diagnosing_deliver[T](
    deliver: Callable[[T], object],
    emit: Callable[[str, dict[str, object]], None],
    repo: str,
    trace: Path,
    parts: FlowLessonParts,
) -> Callable[[T], object]:
    """The delivery, plus an issue diagnosis after its third failed attempt in a row (issue #1152)."""
    watch: list[IssueDiagnosis] = []
    current = [""]

    def run(issue: T) -> object:
        result = deliver(issue)
        number = str(getattr(issue, "external_id", "") or "").removeprefix("GH-")
        if not number.isdigit():
            return result
        current[0] = number
        try:
            if not watch:
                watch.append(
                    IssueDiagnosis(
                        # Every record of one issue names its number, so only those are read (issue #6718).
                        read=lambda: records_naming(trace, current[0]),
                        board=_adapter(repo, parts),
                        emit=emit,
                        last_words=_last_words,
                    )
                )
            watch[0].after_delivery(int(number))
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            emit("issue.diagnosis_failed", {"external_id": number, "error": str(error)[:300]})
        return result

    return run


def _last_words(issues: set[int]) -> dict[str, str]:
    """Each delivery transcript's last words, read from the Claude Code project folders."""
    return last_words(session_history_wiring.claude_code_projects_path(), issues)


def _adapter(repo: str, parts: FlowLessonParts) -> IssueBoard:
    """The board ``parts`` opens for ``repo``, or ``RuntimeError`` without the GitHub App key."""
    adapter = parts.board(repo)
    if adapter is None:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)
    return adapter


def _recent(trace: Path) -> list[dict[str, object]]:
    """The records the flow response reads: its window, and a day before it (issue #6718)."""
    return read_trace_since(trace, datetime.now(UTC) - RECENT - LOOKBACK)


def _response(repo: str, trace: Path, parts: FlowLessonParts) -> FlowResponse:
    return FlowResponse(
        read=lambda: _recent(trace),
        board=_adapter(repo, parts),
        investigate=start_investigation,
        last_words=_last_words,
    )
