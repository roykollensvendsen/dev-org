"""After a merge, the learning session proposes a small change or nothing (MOD-R7, issue #1459)."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.plan.modules import module_learning as ml

if TYPE_CHECKING:
    from pathlib import Path

SKILL = "skills/dev-org-testing/SKILL.md"
OTHER = "skills/dev-org-other/SKILL.md"
BEFORE = "# Testing\n\nRun the module's own tests first.\n"
REPEATED = "Always point TMUX_TMPDIR at throwaway state in a test."


def _delivery() -> ml.MergedDelivery:
    return ml.MergedDelivery(
        issue="issue #1",
        pull_request="PR #2",
        title="Fix the flaky test",
        review_comments=("Use a fake clock.",),
        files={SKILL: BEFORE},
        other_skills={SKILL: BEFORE, OTHER: f"# Other\n\n{REPEATED}\n"},
    )


def _answer(text: str, path: str = SKILL) -> str:
    return json.dumps({"path": path, "text": text})


def _run(answer: str) -> tuple[ml.Outcome, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    prompts: list[str] = []

    def ask(text: str) -> str:
        prompts.append(text)
        return answer

    outcome = ml.learn(_delivery(), ask, lambda name, payload: events.append((name, payload)))
    assert "Use a fake clock." in prompts[0]
    assert BEFORE in prompts[0]
    return outcome, events


def test_nothing_new_is_recorded_and_proposes_no_change() -> None:
    outcome, events = _run("Nothing new.")
    assert outcome.kind == "nothing"
    assert outcome.lesson is None
    assert events[0][0] == ml.LEARNED_EVENT
    assert events[0][1]["outcome"] == "nothing"


def test_a_good_change_is_proposed_with_the_learning_label() -> None:
    outcome, events = _run(_answer(BEFORE + "\nA test that sleeps needs a fake clock.\n"))
    assert outcome.kind == "proposed"
    assert outcome.lesson is not None
    assert outcome.lesson.path == SKILL
    assert events[0][1]["label"] == ml.LEARNING_LABEL
    assert events[0][1]["changed_lines"] == 2


def test_a_change_of_more_than_40_lines_is_refused() -> None:
    lines = "\n".join(f"Step {n} is short." for n in range(45))
    outcome, events = _run(_answer(BEFORE + lines))
    assert outcome.kind == "refused"
    assert any("more than 40" in reason for reason in outcome.reasons)
    assert events[0][1]["outcome"] == "refused"


def test_a_change_that_repeats_another_skill_is_refused() -> None:
    outcome, _ = _run(_answer(BEFORE + REPEATED + "\n"))
    assert outcome.kind == "refused"
    assert any(OTHER in reason for reason in outcome.reasons)


def test_a_skill_past_its_limit_is_refused_with_a_request_to_split() -> None:
    delivery = _delivery()
    full = "\n".join(f"Line {n} here." for n in range(118))
    delivery = ml.MergedDelivery(
        issue="issue #1", pull_request="PR #2", title="t", files={SKILL: full}, other_skills={}
    )
    lesson = ml.Lesson(SKILL, full + "\nOne more.\nAnd another.\nAnd a third.\n")
    reasons = ml.check(lesson, delivery)
    assert any("split the skill" in reason for reason in reasons)


def test_a_guide_named_but_not_shown_is_held_against_its_own_text() -> None:
    """A short new text must not replace a long guide the session was only told the name of (issue #5798)."""
    long_guide = "".join(f"Line {n} here.\n" for n in range(50))
    delivery = replace(_delivery(), other_skills={OTHER: long_guide})
    assert ml.check(ml.Lesson(OTHER, "Only this.\n"), delivery) == [
        "the change touches 51 lines, more than 40"
    ]
    assert OTHER in ml.prompt(delivery)


def test_a_change_outside_skills_and_experts_is_refused() -> None:
    lesson = ml.Lesson("src/dev_org/model/board/board.py", "print('x')\n")
    expected = ["src/dev_org/model/board/board.py is neither a skill nor an expert file"]
    assert ml.check(lesson, _delivery()) == expected


def test_a_module_expert_and_a_domain_expert_are_allowed_homes() -> None:
    for path in ("src/dev_org/entries/tui/AGENTS.md", "experts/testing.md"):
        assert ml.check(ml.Lesson(path, "# Expert\n\nA short line.\n"), _delivery()) == []


def test_a_sentence_too_long_to_read_is_refused() -> None:
    long = " ".join(["word"] * 35) + "."
    reasons = ml.check(ml.Lesson(SKILL, BEFORE + long + "\n"), _delivery())
    assert any("more than 30 words" in reason for reason in reasons)


def test_a_lesson_is_refused_for_the_same_reasons_in_the_same_order() -> None:
    third = "skills/dev-org-third/SKILL.md"
    delivery = replace(
        _delivery(), other_skills={SKILL: REPEATED, OTHER: f"# Other\n\n  {REPEATED}\n", third: REPEATED}
    )
    steps = "".join(f"Step {n} is short.\n" for n in range(130))
    long = " ".join(["word"] * 35) + "."
    breaks_all = f"{BEFORE}{steps}{REPEATED}\n{long}\n"
    assert ml.check(ml.Lesson(SKILL, breaks_all), delivery) == [
        "the change touches 132 lines, more than 40",
        f"{SKILL} would hold 135 lines, more than 120; split the skill instead",
        f"the change repeats what {OTHER} already says",
        f"the change repeats what {third} already says",
        f"a sentence has more than 30 words: {long[:60]}",
    ]
    assert ml.check(ml.Lesson("experts/testing.md", breaks_all), delivery)[:2] == [
        "the change touches 135 lines, more than 40",
        "experts/testing.md would hold 135 lines, more than 60",
    ]
    assert ml.check(ml.Lesson("README.md", breaks_all), delivery) == [
        "README.md is neither a skill nor an expert file"
    ]
    assert ml.check(ml.Lesson(SKILL, BEFORE + "\nUse a fake clock.\n"), delivery) == []


def test_no_function_judging_a_lesson_is_over_complexity_10(tmp_path: Path) -> None:
    (tmp_path / "core").mkdir()
    shutil.copy(ml.__file__, tmp_path / "core" / "module_learning.py")
    (module,) = quality.measure(tmp_path, adapter=PythonAdapter())["modules"]
    assert module["functions"] > 0
    assert module["cc_max"] <= 10


def test_an_unreadable_answer_counts_as_nothing_new() -> None:
    assert ml.parse("I am not sure.") is None
    assert ml.parse('{"path": 3}') is None
