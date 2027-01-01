"""The blind test: three builders, a judge, and the scores that compare (GEN-R40).

Before a version is frozen, three blind builders get the specification and
answer the 24 questions of the annex; a fourth session judges their answers.
This module runs that test through two callables — one that asks a builder,
one that asks the judge — and keeps the whole run in
``iterations/<n>/blind-test.json``. The judge's instruction and model are
fixed with the question set and recorded with the answers, each set of
answers is judged twice and both scores are kept, and the report reads the
lower of the two (GEN-R40).

The core knows only the two callables' contracts, never how a builder or the
judge answers (ADR-DEV-012); the composition root wires them to a real
engine or to the seams of GEN-R44, as it wires the loop's engine. A second
question set, kept outside the repository, can be asked beside ``blind-1``
and its scores stand beside the first in the same file (GEN-R41).

This module reads and writes its own folder and nothing else. It opens no
issue, changes no specification, and decides nothing: a run is kept, and the
defects and proposals the questions give are other slices' work (GEN-R12).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.generation.judge.blind_judge import (
    AGREEMENT_PER_QUESTION,
    BUILDERS,
    MATCH_PER_BUILDER_QUESTION,
    JudgeScores,
    compare_two,
    lower_of_two,
)
from dev_org.core.generation.judge.blind_questions import (
    BLIND_1,
    QUESTION_SET_NAME,
    QuestionSet,
    question_numbers,
    questions,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The schema marker a blind-test file carries (GEN-R40 keeps the run in it).
BLIND_TEST_SCHEMA = "dev-org.blind-test.v1"

#: The name each of the three builders' sessions carries in the record.
BUILDER_NAMES: tuple[str, ...] = ("builder-1", "builder-2", "builder-3")

#: How many times one set of answers is judged; both scores are kept (GEN-R40).
JUDGMENTS = 2


class BlindTestError(RuntimeError):
    """A blind test cannot be run or recorded; the message says why."""


@dataclass(frozen=True)
class BlindBuilder:
    """One builder's answers to a set's questions (GEN-R40).

    ``name`` is the session's name in the record (``builder-1`` and so on)
    and ``answers`` maps each question's number (``Q01``..) to the text the
    builder committed to. Every question of the set has an answer; a set
    without one cannot be judged honestly.
    """

    name: str
    answers: Mapping[str, str]

    def to_dict(self) -> dict[str, object]:
        """The builder as the record holds it: the name and every answer."""
        return {"name": self.name, "answers": dict(self.answers)}

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> BlindBuilder:
        """Read one builder back from the record's shape."""
        raw = data.get("answers", {})
        answers = dict(raw) if isinstance(raw, dict) else {}
        return cls(name=str(data.get("name", "")), answers=answers)


@dataclass(frozen=True)
class ExternalRun:
    """A second set's scores, standing beside the first in the record (GEN-R41).

    The set is kept outside the repository, so the record keeps its name, the
    version it answered, and the judge's instruction and model, together with
    the two judgments — the same three scores, the lower of which a report
    reads. The answers themselves are not repeated here; the first set's are.
    """

    question_set: str
    version: str
    judge_instruction: str
    judge_model: str
    first: JudgeScores
    second: JudgeScores

    def to_dict(self) -> dict[str, object]:
        """The external set's scores as the record holds them."""
        return {
            "question_set": self.question_set,
            "version": self.version,
            "judge": {
                "instruction": self.judge_instruction,
                "model": self.judge_model,
            },
            "answers_settled_by_text": [self.first.settled, self.second.settled],
            "builders_agree": [self.first.agree, self.second.agree],
            "builders_match": [self.first.match, self.second.match],
        }


@dataclass(frozen=True)
class BlindRun:
    """One iteration's blind test of one version, kept whole (GEN-R40).

    ``question_set`` names the set whose questions were asked (``blind-1``),
    ``version`` the specification version the builders answered, and
    ``judge_instruction`` and ``judge_model`` the fixed words and model of the
    judge. ``builders`` are the three builders' answers. ``first`` and
    ``second`` are the two judgments of the same answers; the report prints
    the lower of each pair. ``external`` holds any second set's scores beside
    the first (GEN-R41).
    """

    iteration: int
    version: str
    question_set: str
    judge_instruction: str
    judge_model: str
    builders: tuple[BlindBuilder, ...]
    first: JudgeScores
    second: JudgeScores
    external: tuple[ExternalRun, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a run the record cannot stand with."""
        if self.iteration < 0:
            msg = f"iteration is {self.iteration}, not a count from zero"
            raise BlindTestError(msg)
        if not self.version.strip():
            msg = "a blind test names no version"
            raise BlindTestError(msg)
        if len(self.builders) != BUILDERS:
            msg = f"a blind test has {len(self.builders)} builders, not the three of GEN-R40"
            raise BlindTestError(msg)
        expected = question_numbers(self.question_set)
        for builder in self.builders:
            if sorted(builder.answers) != sorted(expected):
                msg = (
                    f"{builder.name} answered {sorted(builder.answers)}, "
                    f"not every question of {self.question_set}"
                )
                raise BlindTestError(msg)

    @property
    def lower_settled(self) -> int:
        """The lower of the two judgments' settled scores (GEN-R40)."""
        return lower_of_two(self.first.settled, self.second.settled)

    @property
    def lower_agree(self) -> int:
        """The lower of the two judgments' agreement scores (GEN-R40)."""
        return lower_of_two(self.first.agree, self.second.agree)

    @property
    def lower_match(self) -> int:
        """The lower of the two judgments' match scores (GEN-R40)."""
        return lower_of_two(self.first.match, self.second.match)

    def lower(self) -> JudgeScores:
        """The lower judgment, score by score, as the report prints it."""
        return compare_two(self.first, self.second)

    def to_dict(self) -> dict[str, object]:
        """The whole run as the JSON record holds it (GEN-R40).

        The first set's three scores sit at the top under the names the
        report reads, each a pair of the two judgments; the report takes the
        lower. A second set's scores stand beside in ``external_sets``.
        """
        return {
            "schema": BLIND_TEST_SCHEMA,
            "iteration": self.iteration,
            "question_set": self.question_set,
            "version": self.version,
            "judge": {
                "instruction": self.judge_instruction,
                "model": self.judge_model,
            },
            "builders": [builder.to_dict() for builder in self.builders],
            "answers_settled_by_text": [self.first.settled, self.second.settled],
            "builders_agree": [self.first.agree, self.second.agree],
            "builders_match": [self.first.match, self.second.match],
            "external_sets": [external.to_dict() for external in self.external],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> BlindRun:
        """Read one run back, refusing a shape it cannot hold."""
        schema = str(data.get("schema", ""))
        if schema != BLIND_TEST_SCHEMA:
            msg = f"a blind-test file carries schema {schema!r}, not {BLIND_TEST_SCHEMA!r}"
            raise BlindTestError(msg)
        iteration = int(str(data.get("iteration", "-1")))
        version = str(data.get("version", ""))
        question_set = str(data.get("question_set", QUESTION_SET_NAME))
        judge = data.get("judge", {})
        judge_data = judge if isinstance(judge, dict) else {}
        raw_builders = data.get("builders", [])
        if not isinstance(raw_builders, list):
            raw_builders = []
        builders = tuple(
            BlindBuilder.from_dict(dict(item)) for item in raw_builders if isinstance(item, dict)
        )
        settled = _pair(data.get("answers_settled_by_text"))
        agree = _pair(data.get("builders_agree"))
        match = _pair(data.get("builders_match"))
        external = tuple(_external_in(item) for item in _list(data.get("external_sets")))
        return cls(
            iteration=iteration,
            version=version,
            question_set=question_set,
            judge_instruction=str(judge_data.get("instruction", "")),
            judge_model=str(judge_data.get("model", "")),
            builders=builders,
            first=JudgeScores(settled=settled[0], agree=agree[0], match=match[0]),
            second=JudgeScores(settled=settled[1], agree=agree[1], match=match[1]),
            external=external,
        )

    def render(self) -> str:
        """The run as the record prints it, the lower of each pair (GEN-E2).

        The three rows are the ones the report compares across versions; the
        totals are the set's 24 questions, 48 agreements and 144 matches.
        """
        count = len(questions(self.question_set))
        settled = self.lower_settled
        agree = self.lower_agree
        match = self.lower_match
        return (
            f"blind test of version {self.version}\n"
            f"  answers settled by the text     {settled} of {count}\n"
            f"  builders agree with each other  {agree} of {AGREEMENT_PER_QUESTION * count}\n"
            f"  builders match the product      {match} of {MATCH_PER_BUILDER_QUESTION * count * BUILDERS}"
        )


class BlindTestStore:
    """Reads and writes ``iterations/<n>/blind-test.json`` under one root.

    The root is the repository whose board holds the iteration's slices, the
    same root the defect list and the report write under. The store writes
    back to this file and to no other place; it opens no issue and changes no
    specification.
    """

    def __init__(self, root: str | Path) -> None:
        """Bind the store to the repository root that holds ``iterations/``."""
        self.root = Path(root)

    def path_for(self, iteration: int) -> Path:
        """The file one iteration's blind test lies in (GEN-R40)."""
        return self.root / "iterations" / str(iteration) / "blind-test.json"

    def load(self, iteration: int) -> BlindRun:
        """Read one iteration's run, refusing a missing or foreign file."""
        path = self.path_for(iteration)
        if not path.exists():
            msg = f"no blind test is recorded for iteration {iteration}"
            raise BlindTestError(msg)
        data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
        return BlindRun.from_dict(data)

    def save(self, run: BlindRun) -> Path:
        """Write one iteration's run to its file, making the folder."""
        path = self.path_for(run.iteration)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(run.to_dict(), indent=2) + "\n", encoding="utf-8")
        return path


def run(  # noqa: PLR0913 - the seven names are the run's own contract, not a grouping
    *,
    root: str | Path,
    iteration: int,
    version: str,
    question_set: QuestionSet = BLIND_1,
    ask_builder: Callable[[QuestionSet, int], Mapping[str, str]],
    ask_judge: Callable[[QuestionSet, tuple[Mapping[str, str], ...]], JudgeScores],
    external_sets: Sequence[QuestionSet] = (),
) -> BlindRun:
    """Run the blind test on one version and keep it in ``iterations/<n>``.

    The two callables are the whole of what the core knows about the outside:
    ``ask_builder`` answers one builder's set (index 0, 1, 2) with a mapping
    of every question number to its answer, and ``ask_judge`` judges one set
    of answers with one :class:`JudgeScores`. Each set of answers is judged
    twice, as GEN-R40 says. Every set named in ``external_sets`` is asked too
    and its scores stand beside the first's. The run is saved whole and
    returned.
    """
    store = BlindTestStore(root)
    builder_sets: list[Mapping[str, str]] = []
    builders: list[BlindBuilder] = []
    for index in range(BUILDERS):
        answers = ask_builder(question_set, index)
        builder_sets.append(answers)
        builders.append(BlindBuilder(name=BUILDER_NAMES[index], answers=dict(answers)))
    first = ask_judge(question_set, tuple(builder_sets))
    second = ask_judge(question_set, tuple(builder_sets))
    first.for_count(question_set.count())
    second.for_count(question_set.count())
    external = tuple(
        _ask_external(question_set=other, version=version, ask_judge=ask_judge, builders=tuple(builders))
        for other in external_sets
    )
    run_ = BlindRun(
        iteration=iteration,
        version=version,
        question_set=question_set.name,
        judge_instruction=question_set.judge_instruction,
        judge_model=question_set.judge_model,
        builders=tuple(builders),
        first=first,
        second=second,
        external=external,
    )
    store.save(run_)
    return run_


def _ask_external(
    *,
    question_set: QuestionSet,
    version: str,
    ask_judge: Callable[[QuestionSet, tuple[Mapping[str, str], ...]], JudgeScores],
    builders: tuple[BlindBuilder, ...],
) -> ExternalRun:
    """Ask the judge for one external set's scores, judged twice (GEN-R41)."""
    first = ask_judge(question_set, tuple(builder.answers for builder in builders))
    second = ask_judge(question_set, tuple(builder.answers for builder in builders))
    first.for_count(question_set.count())
    second.for_count(question_set.count())
    return ExternalRun(
        question_set=question_set.name,
        version=version,
        judge_instruction=question_set.judge_instruction,
        judge_model=question_set.judge_model,
        first=first,
        second=second,
    )


def _pair(value: object) -> tuple[int, int]:
    """The two judgments of one score, refusing anything but a pair."""
    if not isinstance(value, list) or len(value) != JUDGMENTS:
        msg = "a blind test's score must keep the two judgments, a pair"
        raise BlindTestError(msg)
    try:
        return (int(value[0]), int(value[1]))
    except (TypeError, ValueError) as err:
        msg = f"a judgment is not a number: {err}"
        raise BlindTestError(msg) from err


def _list(value: object) -> list[dict[str, object]]:
    """The record's ``external_sets`` as a list of objects, or empty."""
    if value is None:
        return []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _external_in(data: dict[str, object]) -> ExternalRun:
    """Read one external set's scores back from the record's shape."""
    judge = data.get("judge", {})
    judge_data = judge if isinstance(judge, dict) else {}
    settled = _pair(data.get("answers_settled_by_text"))
    agree = _pair(data.get("builders_agree"))
    match = _pair(data.get("builders_match"))
    return ExternalRun(
        question_set=str(data.get("question_set", "")),
        version=str(data.get("version", "")),
        judge_instruction=str(judge_data.get("instruction", "")),
        judge_model=str(judge_data.get("model", "")),
        first=JudgeScores(settled=settled[0], agree=agree[0], match=match[0]),
        second=JudgeScores(settled=settled[1], agree=agree[1], match=match[1]),
    )


__all__ = [
    "BLIND_TEST_SCHEMA",
    "BUILDER_NAMES",
    "BlindBuilder",
    "BlindRun",
    "BlindTestError",
    "BlindTestStore",
    "ExternalRun",
    "run",
]
