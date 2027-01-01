"""The blind test: three builders, a judge, and the scores that compare.

src/dev_org/core/generation/judge/blind_questions.py carries the set ``blind-1`` word for word
from the annex (GEN-R41), blind_judge.py models one judgment and the lower of
two (GEN-R40), and blind_test.py runs the test through two callables and keeps
``iterations/<n>/blind-test.json`` with the judge's instruction and model,
the three builders' answers, and both judgments of every score. These tests
drive the record directly and the run through seams: no engine is named, the
core knows only the callables' contracts (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.generation.judge.blind_judge import (
    JudgeScores,
    compare_two,
    lower_of_two,
)
from dev_org.core.generation.judge.blind_questions import (
    BLIND_1,
    QUESTION_SET_NAME,
    Question,
    QuestionSet,
    load_external_set,
    question_numbers,
    questions,
)
from dev_org.core.generation.judge.blind_test import (
    BLIND_TEST_SCHEMA,
    BlindBuilder,
    BlindRun,
    BlindTestError,
    BlindTestStore,
    run,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# helpers: run the test through seams


def _answers(question_set: QuestionSet) -> dict[str, str]:
    """One builder's answers: every question answered with a fixed text."""
    return {question.number: f"answer {question.number}" for question in question_set.questions}


def _judge_from(*, settled: int, agree: int, match: int) -> Callable:
    """A judge that gives one fixed judgment, so a run can control both calls."""
    return lambda _question_set, _builder_sets: JudgeScores(settled=settled, agree=agree, match=match)


def _run_judge(first: JudgeScores, second: JudgeScores) -> Callable:
    """A judge that gives ``first`` on its first call and ``second`` on its second."""

    def judge(_question_set, _builder_sets):
        nonlocal first, second
        result, first, second = first, second, first
        return result

    return judge


def _run_basic(root, *, version="0.42", first=None, second=None):
    """Run the blind test on ``blind-1`` with deterministic fake sessions."""
    first = first or JudgeScores(settled=5, agree=38, match=49)
    second = second or JudgeScores(settled=6, agree=39, match=50)
    return run(
        root=root,
        iteration=1,
        version=version,
        ask_builder=lambda question_set, _index: _answers(question_set),
        ask_judge=_run_judge(first, second),
    )


# blind_questions: the set blind-1, frozen as the annex prints it


def test_blind_1_carries_the_24_questions_of_the_annex_numbers_q01_to_q24():
    assert len(BLIND_1.questions) == 24
    assert question_numbers() == tuple(f"Q{n:02d}" for n in range(1, 25))


def test_every_question_has_a_category_and_a_text():
    for question in BLIND_1.questions:
        assert question.number.startswith("Q")
        assert question.category
        assert question.text


def test_the_first_and_last_questions_match_the_annex_word_for_word():
    q01, q24 = BLIND_1.questions[0], BLIND_1.questions[-1]
    assert q01.number == "Q01"
    assert q01.category == "Command line"
    assert q24.number == "Q24"
    assert "credentials and configuration" in q24.text


def test_the_set_blind_1_is_the_same_every_read():
    assert questions() == BLIND_1.questions
    assert BLIND_1.name == QUESTION_SET_NAME
    assert len(BLIND_1.questions) == 24


def test_an_unknown_set_name_is_refused_not_guessed():
    with pytest.raises(ValueError, match="no question set named"):
        questions("blind-9")


def test_a_question_refuses_a_part_the_record_cannot_stand_with():
    with pytest.raises(ValueError, match="Q"):
        Question(number="R01", category="c", text="t")
    with pytest.raises(ValueError, match="category"):
        Question(number="Q01", category="  ", text="t")
    with pytest.raises(ValueError, match="text"):
        Question(number="Q01", category="c", text="")


def test_an_external_question_set_is_read_from_outside_the_repository(tmp_path):
    path = tmp_path / "blind-2.json"
    path.write_text(
        '{"schema": "dev-org.question-set.v1", "name": "blind-2", '
        '"questions": [{"number": "Q01", "category": "c", "text": "first"}]}',
        encoding="utf-8",
    )
    question_set = load_external_set(path)
    assert question_set.name == "blind-2"
    assert question_set.count() == 1
    assert question_set.questions[0].text == "first"


def test_an_external_set_of_an_unknown_schema_is_refused(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"name": "x", "questions": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        load_external_set(path)


# blind_judge: one judgment and the lower of two


def test_a_judgment_refuses_a_negative_score():
    with pytest.raises((ValueError, RuntimeError), match="never below zero"):
        JudgeScores(settled=-1, agree=0, match=0)


def test_a_judgment_reads_within_the_set_bounds():
    scores = JudgeScores(settled=24, agree=48, match=144)
    scores.for_count(24)  # exactly the bounds of blind-1


def test_a_judgment_read_outside_the_set_bounds_is_refused():
    scores = JudgeScores(settled=25, agree=0, match=0)
    with pytest.raises(RuntimeError, match="settled 25 of 24"):
        scores.for_count(24)
    with pytest.raises(RuntimeError, match="agree"):
        JudgeScores(settled=0, agree=49, match=0).for_count(24)
    with pytest.raises(RuntimeError, match="match"):
        JudgeScores(settled=0, agree=0, match=145).for_count(24)


def test_lower_of_two_returns_the_lower():
    assert lower_of_two(5, 6) == 5
    assert lower_of_two(6, 5) == 5
    assert lower_of_two(5, 5) == 5


def test_compare_two_takes_the_lower_of_each_score():
    lower = compare_two(
        JudgeScores(settled=5, agree=38, match=49),
        JudgeScores(settled=7, agree=40, match=50),
    )
    assert (lower.settled, lower.agree, lower.match) == (5, 38, 49)


def test_a_judgment_round_trips_through_its_record_shape():
    scores = JudgeScores(settled=5, agree=38, match=49)
    assert JudgeScores.from_dict(scores.to_dict()) == scores


# the run and the record, kept under iterations


def test_run_asks_three_builders_and_a_judge_twice(tmp_path):
    asked: list[int] = []

    def builder(question_set, index):
        asked.append(index)
        return _answers(question_set)

    run(
        root=tmp_path,
        iteration=1,
        version="0.42",
        ask_builder=builder,
        ask_judge=_judge_from(settled=5, agree=38, match=49),
    )

    assert asked == [0, 1, 2]


def test_the_record_is_kept_in_iterations_under_blind_test_json(tmp_path):
    the_run = _run_basic(tmp_path)

    path = BlindTestStore(tmp_path).path_for(1)
    data = path.read_text(encoding="utf-8")
    assert BLIND_TEST_SCHEMA in data
    assert '"iteration": 1' in data
    assert the_run.version == "0.42"


def test_the_file_keeps_the_judges_instruction_and_model_with_the_answers(tmp_path):
    _run_basic(tmp_path)

    data = BlindTestStore(tmp_path).path_for(1).read_text(encoding="utf-8")
    assert "judge" in data
    assert BLIND_1.judge_model in data
    assert '"builder-1"' in data
    assert '"Q01"' in data


def test_the_file_keeps_both_judgments_of_each_score(tmp_path):
    _run_basic(tmp_path)

    data = BlindTestStore(tmp_path).load(1)
    assert data.first.settled == 5
    assert data.second.settled == 6
    assert (data.first.agree, data.second.agree) == (38, 39)
    assert (data.first.match, data.second.match) == (49, 50)


def test_the_report_prints_the_lower_of_the_two_judgments(tmp_path):
    the_run = _run_basic(tmp_path)

    assert the_run.lower_settled == 5
    assert the_run.lower_agree == 38
    assert the_run.lower_match == 49
    rendered = the_run.render()
    assert "settled by the text     5 of 24" in rendered
    assert "builders agree with each other  38 of 48" in rendered
    assert "builders match the product      49 of 144" in rendered


def test_the_file_shape_names_the_scores_the_report_reads(tmp_path):
    _run_basic(tmp_path)

    path = BlindTestStore(tmp_path).path_for(1)
    text = path.read_text(encoding="utf-8")
    # The report's reader looks for these three keys, each the two judgments.
    assert '"answers_settled_by_text"' in text
    assert '"builders_agree"' in text
    assert '"builders_match"' in text
    data = BlindTestStore(tmp_path).load(1)
    assert data.first.settled == 5
    assert data.second.settled == 6
    assert data.first.agree == 38
    assert data.second.agree == 39
    assert data.first.match == 49
    assert data.second.match == 50


def test_a_run_refuses_a_judgment_out_of_the_sets_bounds(tmp_path):
    with pytest.raises(RuntimeError, match="settled"):
        run(
            root=tmp_path,
            iteration=1,
            version="0.42",
            ask_builder=lambda question_set, _index: _answers(question_set),
            ask_judge=_judge_from(settled=25, agree=0, match=0),
        )


def test_a_run_refuses_a_builder_that_missed_a_question(tmp_path):
    incomplete = {q.number: f"a {q.number}" for q in BLIND_1.questions[:23]}
    with pytest.raises(BlindTestError, match="not every question"):
        run(
            root=tmp_path,
            iteration=1,
            version="0.42",
            ask_builder=lambda _question_set, _index: incomplete,
            ask_judge=_judge_from(settled=5, agree=38, match=49),
        )


def test_a_run_refuses_wrong_builder_count_or_a_missing_version():
    with pytest.raises(BlindTestError, match="three"):
        BlindRun(
            iteration=1,
            version="0.42",
            question_set=QUESTION_SET_NAME,
            judge_instruction="j",
            judge_model="m",
            builders=(BlindBuilder(name="builder-1", answers=_answers(BLIND_1)),),
            first=JudgeScores(5, 38, 49),
            second=JudgeScores(6, 39, 50),
        )
    with pytest.raises(BlindTestError, match="no version"):
        BlindRun(
            iteration=1,
            version="  ",
            question_set=QUESTION_SET_NAME,
            judge_instruction="j",
            judge_model="m",
            builders=tuple(BlindBuilder(name=f"builder-{i}", answers=_answers(BLIND_1)) for i in range(1, 4)),
            first=JudgeScores(5, 38, 49),
            second=JudgeScores(6, 39, 50),
        )


def test_the_store_round_trips_a_run(tmp_path):
    a_run = _run_basic(tmp_path)

    store = BlindTestStore(tmp_path)
    read_back = store.load(1)
    assert read_back == a_run
    assert read_back.builders[0].name == "builder-1"
    assert read_back.builders[0].answers["Q01"] == "answer Q01"


def test_the_store_refuses_a_missing_run_and_a_foreign_schema(tmp_path):
    store = BlindTestStore(tmp_path)
    with pytest.raises(BlindTestError, match="no blind test"):
        store.load(2)

    path = store.path_for(1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"schema": "something.else"}', encoding="utf-8")
    with pytest.raises(BlindTestError, match="schema"):
        store.load(1)


def test_a_second_set_kept_outside_the_repository_is_asked_and_stands_beside(tmp_path):
    external = QuestionSet(
        name="blind-outside",
        questions=(Question(number="Q01", category="c", text="outside question"),),
    )

    def judge(_question_set, _builder_sets):
        return JudgeScores(settled=1, agree=2, match=3)

    the_run = run(
        root=tmp_path,
        iteration=1,
        version="0.42",
        ask_builder=lambda question_set, _index: _answers(question_set),
        ask_judge=judge,
        external_sets=(external,),
    )

    assert len(the_run.external) == 1
    external_run = the_run.external[0]
    assert external_run.question_set == "blind-outside"
    assert external_run.first.settled == 1
    assert external_run.second.settled == 1

    read_back = BlindTestStore(tmp_path).load(1)
    assert len(read_back.external) == 1
    assert read_back.external[0].question_set == "blind-outside"
