"""The flow diagnosis finds transcripts and names the real cause (issue #1291).

Diagnosis #1277 found no transcript although Claude Code kept them, and it
labelled attempts ``engine-stops-early`` that a verdict on their criteria
had refused with a reason.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.adapters.agents.session_history import claude_code_folder
from dev_org.core.delivery.failures.issue_diagnosis import DIAGNOSED, IssueDiagnosis
from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.entries.commands.diagnose import last_words

if TYPE_CHECKING:
    from pathlib import Path

_T0 = datetime(2026, 12, 16, 22, 0, tzinfo=UTC)

_NOT_MET = "Not met: `test_a_database_at_version_n_is_brought_to_n_plus_one_only_when_asked` was not found."


def _attempt(issue: int, n: int, unchecked: list[dict[str, object]]) -> list[dict[str, object]]:
    """One attempt that ended a draft three minutes in: well under the engine's time."""
    start = _T0 + timedelta(minutes=30 * n)
    attempt = f"a-t-GH-{issue}-{n}"
    began: dict[str, object] = {
        "event_type": "delivery.started",
        "task_id": f"t-GH-{issue}",
        "attempt_id": attempt,
        "occurred_at": start.isoformat(),
    }
    end: dict[str, object] = {
        "event_type": "delivery.ended",
        "task_id": f"t-GH-{issue}",
        "attempt_id": attempt,
        "external_id": f"GH-{issue}",
        "occurred_at": (start + timedelta(minutes=3)).isoformat(),
        "payload": {
            "pr_opened": True,
            "draft": True,
            "partial": False,
            "reason": "opened a draft pull request",
            "unchecked_criteria": unchecked,
        },
    }
    return [began, end]


def _transcript(folder: Path, text: str) -> None:
    folder.mkdir(parents=True)
    entry = {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}
    (folder / "session.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")


def test_a_workspace_path_with_a_dot_finds_its_claude_code_transcript(tmp_path: Path) -> None:
    work = tmp_path / "home" / "roy" / ".local" / "state" / "dev-org" / "work"
    workspace = work / "devorg" / "291-one-storage-contract"
    projects = tmp_path / "projects"
    _transcript(projects / claude_code_folder(workspace), "Issue #291 is done but one test is skipped")
    _transcript(projects / claude_code_folder(work / "devorg" / "2910-another-issue"), "not this one")

    assert claude_code_folder("/home/roy/.local/w") == "-home-roy--local-w"
    assert last_words(projects, {291}, work=work) == {"291": "Issue #291 is done but one test is skipped"}


def test_an_attempt_refused_on_its_criteria_is_named_by_its_verdict_not_as_stopping_early() -> None:
    refused = [{"criterion": 3, "why": _NOT_MET}]
    records = [*_attempt(291, 1, refused), *_attempt(291, 2, refused), *_attempt(419, 3, [])]

    result = diagnose(
        records, since=_T0, until=_T0 + timedelta(hours=3), last_words={"419": "I stop here for now"}
    )

    kinds = {finding.kind: finding for finding in result.findings}
    assert kinds["evidence-refused"].issues == (291,)
    assert kinds["evidence-refused"].evidence["lines"]["a-t-GH-291-1"] == [_NOT_MET]  # type: ignore[index]
    assert kinds["engine-stops-early"].issues == (419,)
    assert kinds["engine-stops-early"].evidence["last_words"] == {"a-t-GH-419-3": "I stop here for now"}


class _Board:
    def __init__(self) -> None:
        self.comments: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del title, body, labels, milestone
        return "2001"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id, label


def test_issue_diagnosed_names_the_verdict_kind_for_an_attempt_refused_on_its_criteria() -> None:
    refused = [{"criterion": 3, "why": _NOT_MET}]
    records = [record for n in range(3) for record in _attempt(291, n, refused)]
    emitted: list[tuple[str, dict[str, object]]] = []

    IssueDiagnosis(
        read=lambda: records, board=_Board(), emit=lambda kind, data: emitted.append((kind, data))
    ).after_delivery(291)

    assert [(kind, data["findings"]) for kind, data in emitted] == [(DIAGNOSED, ["evidence-refused"])]
