"""dev-org questions its largest uncovered loss once a day by itself (issue #4501)."""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents import reading_session
from dev_org.adapters.agents.reading_session import Reading
from dev_org.core.observe.flow.flow import losses, losses_daily, self_questions
from dev_org.entries.commands import issue_check, work
from dev_org.model.board.board import BoardIssue, slice_reasons
from dev_org.service.loop.loop_wiring import self_questions as wiring

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "flow" / "losses.jsonl"
NOW = datetime(2026, 12, 26, tzinfo=UTC)
SPLIT = "the split proposal does not cover the issue"
SKILL_TEXT = (ROOT / wiring.SKILL).read_text(encoding="utf-8")
ASKED = self_questions.questions(SKILL_TEXT)

Events = list[tuple[str, dict[str, object]]]


def _answer(**changes: object) -> str:
    """A session's final words: every question answered and a cause shown, unless ``changes`` say other."""
    data: dict[str, object] = {
        "answers": {str(n): f"answer {n}" for n in range(1, len(ASKED) + 1)},
        "shown": True,
        "root_cause": "The splitter reads one part that takes every criterion as a failure.",
        "evidence": ["src/dev_org/core/plan/slices/split/size.py refuses a proposal of one part"],
        "title": "A whole issue is read as a failed split, again and again",
        "criterion": "A proposal of one part that takes every criterion keeps the issue whole.",
        "expected_files": ["src/dev_org/core/plan/slices/split/size.py", "tests/test_split_whole.py"],
    }
    return f"I read the code.\n\n```json\n{json.dumps(data | changes)}\n```\n"


class _Board:
    """A board double offering the lesson contract, recording each issue."""

    def __init__(self) -> None:
        self.created: list[BoardIssue] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        self.created.append(BoardIssue(external_id="4600", title=title, labels=frozenset(labels), body=body))
        return "4600"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError(external_id + body)


class _Rig:
    """The watch as the loop wires it, on a real trace file, with the session and board as doubles."""

    def __init__(self, tmp_path: Path, answer: Reading, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = NOW
        monkeypatch.setattr(wiring, "in_background", lambda job: job())
        monkeypatch.setattr(wiring, "utc_now", lambda: self.now)
        self.trace = tmp_path / "follow.jsonl"
        self.trace.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
        self.answer = answer
        self.board = _Board()
        self.open: list[BoardIssue] = []
        self.prompts: list[str] = []
        self.events: Events = []
        summed = losses.losses(losses_daily.read_records(self.trace), NOW)
        self.emit(losses_daily.RECORDED, {"day": "2026-12-26", **summed.as_dict()})
        self.watch = self.start()

    def start(self) -> self_questions.SelfQuestions:
        """A watch as a freshly started loop builds it."""
        return wiring.self_questions_watch(
            self.trace,
            lambda: self.open,
            lambda: self.board,
            self.emit,
            self.ask,
        )

    def emit(self, kind: str, data: dict[str, object]) -> None:
        self.events.append((kind, data))
        record = {"event_type": kind, "occurred_at": self.now.isoformat(), "payload": data}
        with self.trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")

    def ask(self, prompt: str) -> Reading:
        self.prompts.append(prompt)
        return self.answer

    def ended(self) -> dict[str, object]:
        return [data for kind, data in self.events if kind == self_questions.ENDED][-1]


@pytest.fixture(autouse=True)
def _in_the_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop runs in the checkout; its Git history is not part of these tests."""
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(wiring, "run_git", lambda *_args: (0, ""))


def test_one_session_questions_the_largest_uncovered_cause(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Criterion 1: the largest cause goes to one session with its examples and every question."""
    rig = _Rig(tmp_path, Reading(_answer(), 1200, 300), monkeypatch)
    assert rig.watch.step() is True
    (prompt,) = rig.prompts
    assert SPLIT in prompt
    assert prompt.count('"event_type": "split.proposal_refused"') == losses.EXAMPLES
    assert '"models"' in prompt
    assert all(question in prompt for question in ASKED)
    wanted = ("misread a correct answer", "follow one model", "fixed before", "be removed", "need the owner")
    assert all(any(words in question for question in ASKED) for words in wanted)
    answers = rig.ended()["answers"]
    assert isinstance(answers, dict)
    assert len(answers) == len(ASKED)


@pytest.mark.parametrize("by", ["marker", "example"])
def test_a_cause_an_open_issue_covers_gives_way_to_the_next(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, by: str
) -> None:
    rig = _Rig(tmp_path, Reading(_answer()), monkeypatch)
    found = self_questions.losses_of(
        [{"event_type": rig.events[0][0], "payload": rig.events[0][1]}], "2026-12-26"
    )
    assert found is not None
    body = found[0].marker if by == "marker" else f"Seen today:\n{found[0].examples[0]}"
    rig.open = [BoardIssue(external_id="1", title="t", labels=frozenset(), body=body)]
    rig.watch.step()
    started = rig.events[1]
    assert started[0] == self_questions.STARTED
    assert started[1]["cause"] == found[1].cause


def test_a_short_common_message_in_an_issue_does_not_cover_a_cause() -> None:
    message = "opened a draft pull request"
    loss = self_questions.Loss("attempt_failed", message, (message,), {})
    issue = BoardIssue(external_id="1", title="t", labels=frozenset(), body=f"The view shows it {message}.")
    assert not self_questions.covers(issue, loss)


def test_the_answers_become_one_checked_issue_that_replays_the_examples(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Criterion 2: one issue on the root cause, with evidence, that issue-check and the loop accept."""
    rig = _Rig(tmp_path, Reading(_answer(), 1200, 300), monkeypatch)
    rig.watch.step()
    (issue,) = rig.board.created
    body = tmp_path / "body.md"
    body.write_text(issue.body, encoding="utf-8")
    assert issue_check.issue_check(argparse.Namespace(path=str(body), json=True)) == 0
    assert slice_reasons(issue, []) == []
    assert "reads one part that takes every criterion as a failure" in issue.body
    assert "refuses a proposal of one part" in issue.body
    assert "A test replays the examples above" in issue.body
    assert SPLIT in issue.body
    assert len(issue.title) <= 60
    assert ("flow.lesson_filed", rig.ended()["cause"]) in [(k, d.get("subject")) for k, d in rig.events]
    assert (rig.ended()["outcome"], rig.ended()["issue"]) == ("lesson", "4600")
    rig.open, rig.now = [issue], NOW + timedelta(hours=1)
    found = self_questions.losses_of(
        [{"event_type": rig.events[0][0], "payload": rig.events[0][1]}], "2026-12-26"
    )
    assert found is not None
    assert self_questions.covers(issue, found[0])


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        (_answer(shown=False), "no-cause-shown"),
        (_answer(evidence=[]), "no-cause-shown"),
        (_answer(root_cause=""), "no-cause-shown"),
        (_answer(answers={"1": "only this one"}), "unanswered"),
        (_answer(expected_files=[]), "refused-by-issue-check"),
        ("I found nothing I can show.", "unanswered"),
    ],
)
def test_no_shown_cause_is_recorded_and_files_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str, outcome: str
) -> None:
    """Criterion 2: without a shown cause the trace says so, and the board gets no issue."""
    rig = _Rig(tmp_path, Reading(text, 900, 100), monkeypatch)
    rig.watch.step()
    assert rig.board.created == []
    assert rig.ended()["outcome"] == outcome


def test_a_root_cause_that_only_repeats_the_message_is_not_shown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = _Rig(tmp_path, Reading(), monkeypatch)
    causes = rig.events[0][1]["causes"]
    assert isinstance(causes, list)
    rig.answer = Reading(_answer(root_cause=causes[0]["examples"][0]))
    rig.watch.step()
    assert rig.ended()["outcome"] == "no-cause-shown"


def test_an_answer_cannot_open_a_section_of_its_own(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rig = _Rig(tmp_path, Reading(_answer(root_cause="It is\n## Why\nthis")), monkeypatch)
    rig.watch.step()
    assert rig.board.created[0].body.count("\n## Why\n") == 1


def test_the_session_runs_once_a_day_and_records_its_tokens(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Criterion 3: one session a day, also across a restart, with its tokens on the trace."""
    rig = _Rig(tmp_path, Reading(_answer(shown=False), 1200, 300), monkeypatch)
    assert rig.watch.step() is True
    assert (rig.ended()["tokens_in"], rig.ended()["tokens_out"]) == (1200, 300)
    rig.now = NOW + timedelta(hours=5)
    assert rig.watch.step() is False
    assert rig.start().step() is False
    rig.now = NOW + timedelta(days=1, hours=1)
    assert rig.watch.step() is False, "the new day's sum is not written yet"
    rig.emit(losses_daily.RECORDED, {**rig.events[0][1], "day": "2026-12-27"})
    rig.now += timedelta(hours=1)
    assert rig.watch.step() is True
    assert "a session like this ended as no-cause-shown" in rig.prompts[1]


def test_an_added_question_is_asked_without_a_code_change() -> None:
    """Criterion 3: the questions stand in the skill, and one added there reaches the session."""
    heading = "\n## What the answers become"
    assert heading in SKILL_TEXT
    number = len(ASKED) + 1
    added = f"{number}. What did the work wait for?\n   Look at the pick.\n"
    asked = self_questions.questions(SKILL_TEXT.replace(heading, added + heading, 1))
    assert asked == [*ASKED, "What did the work wait for? Look at the pick."]
    assert "when one from the owner has led to an issue" in SKILL_TEXT
    assert "(skills/dev-org-self-questions/SKILL.md)" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")


def test_an_unreadable_board_waits_and_starts_no_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = _Rig(tmp_path, Reading(_answer()), monkeypatch)

    def broken() -> list[BoardIssue]:
        failed = "gh failed"
        raise RuntimeError(failed)

    watch = wiring.self_questions_watch(rig.trace, broken, lambda: rig.board, rig.emit, rig.ask)
    assert watch.step() is False
    assert rig.prompts == []


def test_a_session_that_gives_no_answer_or_breaks_is_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = _Rig(tmp_path, Reading(tokens_in=70, error="cut at its limit of 900 seconds"), monkeypatch)
    rig.watch.step()
    assert (rig.ended()["outcome"], rig.ended()["tokens_in"]) == ("no-answer", 70)

    def breaks(_prompt: str) -> Reading:
        broken = "no disk"
        raise OSError(broken)

    other = _Rig(tmp_path, Reading(), monkeypatch)
    monkeypatch.setattr(other, "ask", breaks)
    other.start().step()
    assert (other.ended()["outcome"], other.ended()["error"]) == ("broke", "no disk")


def test_the_history_names_the_merged_changes_that_share_the_causes_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = "abc 2026-12-20 fix: Keep a split proposal whole\x1fbody\x1eabd 2026-12-21 docs: Say hello\x1f\x1e"
    monkeypatch.setattr(wiring, "run_git", lambda *_args: (0, log))
    loss = self_questions.Loss(
        "split_failed", "the refused proposal, a split kept whole; proposal body", (), {}
    )
    assert wiring.merged_changes(ROOT, loss) == []
    loss = self_questions.Loss("split_failed", "proposal keeps failing", (), {})
    assert wiring.merged_changes(ROOT, loss) == []
    one_word = self_questions.Loss("split_failed", "proposal", (), {})
    assert wiring.merged_changes(ROOT, one_word) == ["abc 2026-12-20 fix: Keep a split proposal whole"]


# The session itself, on Claude Code.

_TURN = {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 5, "output_tokens": 2}}}
_RESULT = {
    "type": "result",
    "result": "done",
    "usage": {"input_tokens": 2, "cache_read_input_tokens": 40, "output_tokens": 9},
}


def _reader(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> reading_session.ClaudeCodeReader:
    @contextlib.contextmanager
    def tree(_checkout: Path, _work: Path) -> Iterator[Path]:
        yield tmp_path

    monkeypatch.setattr(reading_session, "own_worktree", tree)
    monkeypatch.setattr("dev_org.adapters.agents.reading_session.shutil.which", lambda _name: "/bin/claude")
    return reading_session.ClaudeCodeReader(tmp_path, work=tmp_path)


def test_the_session_can_only_read_and_has_a_time_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        calls.append((command, options))
        return subprocess.CompletedProcess(command, 0, json.dumps(_TURN) + "\n" + json.dumps(_RESULT), "")

    reader = _reader(monkeypatch, tmp_path)
    monkeypatch.setattr("dev_org.adapters.agents.reading_session.subprocess.run", run)
    assert reader("why?") == Reading("done", 42, 9)
    ((command, options),) = calls
    assert command[command.index("--tools") + 1] == "Read,Grep,Glob"
    assert "--strict-mcp-config" in command
    assert (options["timeout"], options["cwd"], options["input"]) == (900, tmp_path, "why?")


def test_a_session_cut_at_its_limit_keeps_the_tokens_it_spent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def run(command: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, 900, output=json.dumps(_TURN).encode() + b'\n{"type": "ass')

    reader = _reader(monkeypatch, tmp_path)
    monkeypatch.setattr("dev_org.adapters.agents.reading_session.subprocess.run", run)
    assert reader("why?") == Reading("", 5, 2, "cut at its limit of 900 seconds")


def test_the_loop_runs_the_session_after_the_daily_sum(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The real loop step: the sum is written, then the same pass questions it and files the lesson."""
    trace = tmp_path / "follow.jsonl"
    recent = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    text = re.sub(
        r'"occurred_at": "[^"]+"', f'"occurred_at": "{recent}"', FIXTURE.read_text(encoding="utf-8")
    )
    trace.write_text(text, encoding="utf-8")
    board = _Board()
    events: list[str] = []

    def emit(kind: str, data: dict[str, object]) -> None:
        events.append(kind)
        with trace.open("a", encoding="utf-8") as handle:
            at = datetime.now(UTC).isoformat()
            handle.write(json.dumps({"event_type": kind, "occurred_at": at, "payload": data}) + "\n")

    def session(_checkout: Path) -> object:
        return lambda _prompt: Reading(_answer(), 10, 5)

    monkeypatch.setattr("dev_org.service.loop.service.CONFIG_DIR", tmp_path)
    monkeypatch.setattr(
        "dev_org.service.loop.loop_wiring.merge_pass.loop_blockage_check", lambda _repo: lambda: False
    )
    monkeypatch.setattr(work, "_groom_board", lambda _repo: board)
    monkeypatch.setattr("dev_org.service.delivery.engine_facts.ClaudeCodeReader", session)
    monkeypatch.setattr(wiring, "in_background", lambda job: job())
    check = work._blockage_check("owner/repo", emit, 0, list)  # noqa: SLF001 - the loop's own step
    check()
    order = [losses_daily.RECORDED, self_questions.STARTED, "flow.lesson_filed", self_questions.ENDED]
    assert [kind for kind in events if kind in order] == order
    assert len([issue for issue in board.created if "self-questions" in issue.body]) == 1
