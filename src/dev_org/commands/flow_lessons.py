"""Wire the flow response into the loop (issue #1149).

The loop's flow watch writes ``flow.rate_dropped`` through an event sink.
:func:`responding_sink` wraps that sink so a fall also runs the flow
response: the board is the GitHub adapter, and an unexplained fall starts
one Claude Code session in print mode with the playbook brief. Choosing the
adapter and the engine is this seam's job, never the core's (ADR-DEV-012).
"""

from __future__ import annotations

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.agents.session_history import claude_code_projects_path
from dev_org.commands.diagnose import last_words, read_trace
from dev_org.core.flow_rate import DROPPED, RECOVERED
from dev_org.core.flow_response import FlowResponse
from dev_org.core.issue_diagnosis import IssueDiagnosis
from dev_org.gateway.github import GitHubAdapter
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable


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
    emit: Callable[[str, dict[str, object]], None], repo: str, trace: Path
) -> Callable[[str, dict[str, object]], None]:
    """The event sink, plus the flow response on each ``flow.rate_dropped``."""
    response: list[FlowResponse] = []

    def sink(kind: str, payload: dict[str, object]) -> None:
        emit(kind, payload)
        if kind == RECOVERED and response:  # the fall is over: a new one may investigate
            response[0].on_event(kind, payload, datetime.now(UTC))
        if kind != DROPPED:
            return
        try:
            if not response:
                response.append(_response(repo, trace))
            response[0].on_event(kind, payload, datetime.now(UTC))
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            emit("flow.response_failed", {"error": str(error)[:300]})

    return sink


def diagnosing_deliver[T](
    deliver: Callable[[T], object],
    emit: Callable[[str, dict[str, object]], None],
    repo: str,
    trace: Path,
) -> Callable[[T], object]:
    """The delivery, plus an issue diagnosis after its third failed attempt in a row (issue #1152)."""
    watch: list[IssueDiagnosis] = []

    def run(issue: T) -> object:
        result = deliver(issue)
        number = str(getattr(issue, "external_id", "") or "").removeprefix("GH-")
        if not number.isdigit():
            return result
        try:
            if not watch:
                watch.append(
                    IssueDiagnosis(
                        read=lambda: read_trace(trace),
                        board=_adapter(repo),
                        emit=emit,
                        last_words=lambda issues: last_words(claude_code_projects_path(), issues),
                    )
                )
            watch[0].after_delivery(int(number))
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            emit("issue.diagnosis_failed", {"external_id": number, "error": str(error)[:300]})
        return result

    return run


def _adapter(repo: str) -> GitHubAdapter:
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)
    return GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)


def _response(repo: str, trace: Path) -> FlowResponse:
    return FlowResponse(
        read=lambda: read_trace(trace),
        board=_adapter(repo),
        investigate=start_investigation,
        last_words=lambda issues: last_words(claude_code_projects_path(), issues),
    )
