"""The review step mends a delivery's text before its pull request opens (issue #1443)."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.pr_review import (
    OWNER_CHECKLIST,
    REVIEW_MISSING_LABEL,
    ReviewInput,
    has_placeholder,
    review_delivery,
    reword_commits,
)

if TYPE_CHECKING:
    from pathlib import Path

DRAFT_LINES = (
    "## Intent",
    'The engine left no report. The issue says: "Faster board".',
    "",
    "## What changed",
    "The engine left no report. The commits are listed under the details.",
    "",
    "## What a reviewer should push on",
    "The engine named no weak point.",
    "",
    "## The details, for whoever maintains this",
    "- Issue #7.",
)
DRAFT = "\n".join(DRAFT_LINES)
WHERE = {"task_id": "t-1", "attempt_id": "a-1", "external_id": "GH-7"}


class FakeEngine:
    """An engine that records the prompt and answers with a fixed text."""

    def __init__(self, answer: str = "", *, fails: bool = False) -> None:
        self.answer, self.fails, self.prompts = answer, fails, []

    def review_text(self, prompt: str, cwd: str) -> str:
        self.prompts.append(f"{prompt}\n(in {cwd})")
        if self.fails:
            why = "the session ended without an answer"
            raise RuntimeError(why)
        return self.answer


def _given(commits: dict[str, str] | None = None) -> ReviewInput:
    return ReviewInput(
        issue="Faster board\n\nThe board loads slowly.",
        diff="diff --git a/x b/x",
        commits=commits or {"abc": "feat: make the board load faster"},
        body=DRAFT,
    )


def _no_flags(message: str) -> list[str]:
    return [] if message else ["empty"]


def test_review_rewrites_the_three_parts_and_checks_the_owner_list() -> None:
    answer = {
        "intent": ["The board took four seconds to load; now it takes one."],
        "changed": ["The board reads its rows once instead of per card."],
        "push_on": ["The cache is never cleared during a long session."],
        "findings": ["A speed change needs a table of times before and after."],
    }
    engine, events = FakeEngine("Here it is:\n" + json.dumps(answer)), []
    outcome = review_delivery(engine, _given(), flags=_no_flags, emit=events.append, where=WHERE)

    assert not has_placeholder(outcome.body)
    assert "The board took four seconds to load; now it takes one." in outcome.body
    assert "- The cache is never cleared during a long session." in outcome.body
    assert "## The details, for whoever maintains this" in outcome.body
    assert outcome.changed_parts == ["Intent", "What changed", "What a reviewer should push on"]
    assert not outcome.missing
    assert outcome.labels == []
    prompt = engine.prompts[0]
    assert all(point in prompt for point in OWNER_CHECKLIST)
    assert "diff --git" in prompt
    assert "feat: make the board load faster" in prompt
    assert DRAFT in prompt


def test_a_placeholder_never_survives_even_when_the_review_leaves_it() -> None:
    engine = FakeEngine(json.dumps({"findings": []}))
    outcome = review_delivery(engine, _given(), flags=_no_flags, emit=[].append, where=WHERE)
    assert not has_placeholder(outcome.body)


def test_findings_become_one_comment_and_the_trace_says_what_changed() -> None:
    answer = {"intent": ["Plain intent."], "findings": ["No link to the specification.", "No pictures."]}
    events: list[dict[str, object]] = []
    outcome = review_delivery(
        FakeEngine(json.dumps(answer)), _given(), flags=_no_flags, emit=events.append, where=WHERE
    )
    assert "- No link to the specification." in outcome.comment
    assert "- No pictures." in outcome.comment
    assert "Intent" in outcome.comment
    (event,) = events
    assert event["event_type"] == "pr.reviewed"
    assert event["external_id"] == "GH-7"
    payload = event["payload"]
    assert isinstance(payload, dict)
    assert payload["changed_parts"] == ["Intent"]
    assert payload["findings"] == ["No link to the specification.", "No pictures."]
    assert payload["missing"] is False


def test_a_failed_review_opens_the_draft_with_the_missing_label() -> None:
    events: list[dict[str, object]] = []
    outcome = review_delivery(
        FakeEngine(fails=True), _given(), flags=_no_flags, emit=events.append, where=WHERE
    )
    assert outcome.missing
    assert outcome.labels == [REVIEW_MISSING_LABEL]
    assert "## The details, for whoever maintains this" in outcome.body
    assert not has_placeholder(outcome.body)
    assert "- feat: make the board load faster" in outcome.body
    payload = events[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["missing"] is True
    assert "without an answer" in str(payload["error"])


def test_an_answer_that_is_not_json_counts_as_a_failed_review() -> None:
    outcome = review_delivery(
        FakeEngine("I could not decide."), _given(), flags=_no_flags, emit=[].append, where=WHERE
    )
    assert outcome.labels == [REVIEW_MISSING_LABEL]


def test_only_flagged_commits_are_reworded_and_only_into_a_passing_message() -> None:
    commits = {"bad": "stuff", "good": "feat: add the board", "worse": "things"}

    def flags(message: str) -> list[str]:
        return [] if message.startswith(("feat:", "fix:")) else ["no type"]

    offered = {"bad": "fix: say what the board fix is for", "good": "feat: other", "worse": "still bad"}
    outcome = review_delivery(
        FakeEngine(json.dumps({"commits": offered})),
        _given(commits),
        flags=flags,
        emit=[].append,
        where=WHERE,
    )
    assert outcome.reworded == {"bad": "fix: say what the board fix is for"}


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=env)
    return done.stdout.strip()


def _runner(repo: Path):
    def run(*args: str, env: dict[str, str] | None = None) -> str:
        return _git(repo, *args, env=env)

    return run


def test_rewording_commits_keeps_the_tree_identical(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "dev-org@example.invalid")
    _git(repo, "config", "user.name", "dev-org")
    (repo / "a.txt").write_text("one\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "chore: start")
    _git(repo, "checkout", "-q", "-b", "work")
    for n, message in enumerate(["stuff", "feat: add the second file", "more stuff"]):
        (repo / f"f{n}.txt").write_text(f"{n}\n")
        _git(repo, "add", f"f{n}.txt")
        _git(repo, "commit", "-q", "-m", message)
    shas = _git(repo, "rev-list", "--reverse", "main..work").split()
    tree_before = _git(repo, "rev-parse", "work^{tree}")
    author_before = _git(repo, "log", "--format=%an %aI", "main..work")

    mapping = reword_commits(
        _runner(repo),
        base="main",
        branch="work",
        messages={shas[0]: "feat: add the first file", shas[2]: "feat: add the third file"},
    )

    assert set(mapping) == set(shas)
    assert _git(repo, "rev-parse", "work^{tree}") == tree_before
    assert _git(repo, "log", "--format=%s", "--reverse", "main..work").split("\n") == [
        "feat: add the first file",
        "feat: add the second file",
        "feat: add the third file",
    ]
    assert _git(repo, "log", "--format=%an %aI", "main..work") == author_before
    for old, new in mapping.items():
        assert _git(repo, "rev-parse", f"{old}^{{tree}}") == _git(repo, "rev-parse", f"{new}^{{tree}}")


def test_rewording_nothing_leaves_the_branch_alone(tmp_path: Path) -> None:
    assert reword_commits(_runner(tmp_path), base="main", branch="work", messages={}) == {}
