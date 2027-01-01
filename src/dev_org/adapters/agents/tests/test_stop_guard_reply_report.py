"""An early stop whose report is only in its last message is sent on (issue #4510)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import time
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.stop_guard import StopGuard, report_in_reply
from dev_org.foundation.state.models import Attempt, Task

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

MANDATE = """## Acceptance criteria

- [ ] 1. The first.
- [ ] 2. The second.
"""

#: The opening of the issue #3858 attempt's last message, cut where the trace cut it.
REPLY = '{"intent": ["Each folder in dev-org\'s agents module should hold one job.", "Before this change'


def _write_report(workspace: Path) -> None:
    """Write the two tests and the report file that names them."""
    (workspace / "proof.py").write_text("def test_a(): ...\ndef test_b(): ...\n")
    folder = workspace / ".devorg"
    folder.mkdir(exist_ok=True)
    criteria = {"1": "proof.py::test_a", "2": "proof.py::test_b"}
    report = {"schema": "dev-org.engine-report.v1", "criteria": criteria}
    (folder / "report.json").write_text(json.dumps(report))


def _stop(guard: StopGuard, last_words: str) -> dict[str, object]:
    hook_input = cast("Any", {"hook_event_name": "Stop", "last_assistant_message": last_words})
    return dict(asyncio.run(guard.on_stop(hook_input, None, {"signal": None})))


def _guard(workspace: Path, *, used: float) -> StopGuard:
    return StopGuard(
        workspace=str(workspace),
        criteria=[],
        deadline=time.monotonic() + 1320 - used,
        head=lambda _w: "sha1",
        budget_s=1320,
    )


def test_a_report_written_as_a_reply_is_recognised() -> None:
    assert report_in_reply(REPLY)
    assert report_in_reply('Done.\n```json\n{ "schema": "dev-org.engine-report.v1" }\n```')
    assert not report_in_reply("All criteria are proven and committed.")


def test_an_early_stop_with_the_report_only_in_its_reply_is_told_to_continue(tmp_path: Path) -> None:
    guard = _guard(tmp_path, used=188)
    output = _stop(guard, REPLY)
    assert output["decision"] == "block"
    assert "`.devorg/report.json` does not" in str(output["reason"])
    _write_report(tmp_path)
    again = _stop(guard, REPLY)  # the file is there now: this rule no longer holds it
    assert "`.devorg/report.json` does not" not in str(again.get("reason", ""))


def test_a_reply_report_with_numbered_criteria_asks_for_the_file_first(tmp_path: Path) -> None:
    guard = StopGuard.for_delivery(
        mandate=MANDATE, budget="1320s", workspace=str(tmp_path), head=lambda _w: "sha1"
    )
    guard.deadline = time.monotonic() + 1320 - 188  # the issue #3858 attempt stopped at 188 seconds
    first = _stop(guard, REPLY)
    assert first["decision"] == "block"
    assert "`.devorg/report.json` does not" in str(first["reason"])
    assert "Acceptance criteria" not in str(first["reason"])  # the file is the one thing missing


def test_a_reply_report_is_sent_on_a_bounded_number_of_times(tmp_path: Path) -> None:
    guard = _guard(tmp_path, used=188)
    decisions = [_stop(guard, REPLY).get("decision") for _ in range(5)]
    assert decisions[:3] == ["block", "block", "block"]
    assert decisions[-1] is None  # a stuck engine is never held in a loop


def test_a_late_stop_with_the_report_only_in_its_reply_may_end(tmp_path: Path) -> None:
    assert _stop(_guard(tmp_path, used=1000), REPLY) == {}


class _ReplyReportClient:
    """A session that ends with its report as its reply, and writes the file only when sent on."""

    workspace: ClassVar[str] = ""
    stops: ClassVar[list[dict[str, object]]] = []

    def __init__(self, options: object) -> None:
        self.options = options

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def query(self, prompt: str) -> None:
        del prompt

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        hook_input = {"hook_event_name": "Stop", "last_assistant_message": REPLY}
        while True:
            output = dict(await stop(hook_input, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            _write_report(pathlib.Path(self.workspace))
        nothing: list[object] = []
        for message in nothing:
            yield message


def _init_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    identity = ["-c", "user.name=t", "-c", "user.email=t@t"]
    commit = ["commit", "-q", "--allow-empty", "-m", "x"]
    subprocess.run(["git", "-C", str(path), *identity, *commit], check=True)


def test_an_early_stop_with_a_reply_report_no_longer_ends_as_a_draft(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    _ReplyReportClient.workspace = str(tmp_path)
    _ReplyReportClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_ReplyReportClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    first = _ReplyReportClient.stops[0]
    assert first["decision"] == "block"
    assert "`.devorg/report.json` does not" in str(first["reason"])
    report = json.loads((tmp_path / ".devorg" / "report.json").read_text())
    assert sorted(report["criteria"]) == ["1", "2"]  # the report reached the file, not a draft
