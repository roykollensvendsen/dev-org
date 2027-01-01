"""Every delivery runs the review step before its pull request opens (issue #1453).

The review step of issue #1443 mends a drafted body; these tests run a whole
delivery with test doubles and read the body the gateway was handed and the
trace the delivery wrote.
"""

from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.open_pr import message_flags
from dev_org.core.delivery.steps.delivery.pr_review import PLACEHOLDERS, REVIEW_MISSING_LABEL

REPO = pathlib.Path(__file__).resolve().parents[7]
REVIEWED_INTENT = "The docs gain a page that proves a delivery reaches its pull request."


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


class _Gateway:
    """A gateway double that keeps the body and labels of every pull request it opens."""

    def __init__(self) -> None:
        self.opened: list[dict[str, object]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(self, **fields: object) -> str:
        self.opened.append(fields)
        return f"PR-{len(self.opened)}"

    def find_pr(self, *, branch: str) -> str | None:
        del branch

    def mark_pr_ready(self, pr: str) -> None:
        del pr

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        del pr, labels


class _ReviewingEngine:
    """An engine that commits without leaving a report, and reviews with a fixed answer."""

    def __init__(self, *, fails: bool = False) -> None:
        self.fails, self.prompts = fails, list[str]()

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        marker = where / "docs" / "delivery-proof.md"
        if not marker.exists():
            marker.write_text("Proof of a real delivery.\n")
            _git(where, "add", "docs/delivery-proof.md")
            _git(where, "commit", "-m", "docs: Prove the end-to-end delivery")
        return _git(where, "rev-parse", "HEAD").strip()

    def review_text(self, prompt: str, cwd: str) -> str:
        del cwd
        self.prompts.append(prompt)
        if self.fails:
            message = "the review session ended without an answer"
            raise RuntimeError(message)
        answer = {"intent": [REVIEWED_INTENT], "changed": ["A proof page in the docs."], "push_on": []}
        return json.dumps(answer)


def _deliver(workspace: pathlib.Path, engine: _ReviewingEngine) -> tuple[_Gateway, list[dict[str, object]]]:
    events: list[dict[str, object]] = []
    gateway = _Gateway()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,  # type: ignore[arg-type] - the double offers what the delivery calls
        engine=engine,  # type: ignore[arg-type] - the double satisfies the engine protocol
        engine_budget_s=30,
        event_sink=events.append,
    )
    runner.deliver(external_id="GH-77")
    return gateway, events


def test_a_delivery_with_no_engine_report_opens_with_the_reviewed_body(workspace: pathlib.Path) -> None:
    """AC2: a body carrying "The engine left no report" is replaced before it opens."""
    engine = _ReviewingEngine()
    gateway, _ = _deliver(workspace, engine)

    # The self-review round (issue #4282) asks first; the text review's prompt carries the draft.
    body_reviews = [p for p in engine.prompts if PLACEHOLDERS[0] in p]
    assert body_reviews, "no review prompt carried the drafted body's placeholder"
    body = str(gateway.opened[-1]["body"])
    assert REVIEWED_INTENT in body
    assert PLACEHOLDERS[0] not in body


def test_a_failed_review_still_opens_without_a_placeholder(workspace: pathlib.Path) -> None:
    """A review session that fails opens the factual body with the missing-review label."""
    gateway, _ = _deliver(workspace, _ReviewingEngine(fails=True))

    opened = gateway.opened[-1]
    assert PLACEHOLDERS[0] not in str(opened["body"])
    assert REVIEW_MISSING_LABEL in tuple(opened["labels"])  # type: ignore[arg-type]


def test_the_trace_records_pr_reviewed_before_pr_opened(workspace: pathlib.Path) -> None:
    """AC3: a delivery run end to end with doubles writes ``pr.reviewed`` before ``pr.opened``."""
    _, events = _deliver(workspace, _ReviewingEngine())

    kinds = [e.get("event_type") for e in events]
    assert "pr.reviewed" in kinds
    assert kinds.index("pr.reviewed") < kinds.index("pr.opened")
    reviewed = events[kinds.index("pr.reviewed")]
    assert reviewed["external_id"] == "GH-77"
    assert "Intent" in reviewed["payload"]["changed_parts"]  # type: ignore[index]


def test_the_message_checks_are_the_repositorys_own_scripts() -> None:
    """AC2: the checks the review reads come from ``check_message.py`` and ``readable.py``."""
    flags = message_flags(REPO)

    good = flags("feat: Add the thing\n\nIt adds the thing.\n")
    assert set(flags("Added stuff")) - set(good)  # no type in the subject: the message table refuses it
    long_sentence = " ".join(["word"] * 45) + "."
    assert any("words" in said for said in flags(f"docs: Explain the step\n\n{long_sentence}\n"))
