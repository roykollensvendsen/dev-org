"""The blind test's judge: the three scores a set of answers earns (GEN-R40).

A fourth session judges the three builders' answers to the questions of the
annex, giving three scores that the report compares across versions. Settled
is one point for each question the text fixes (of 24); agreement is 2 when
all three builders match and 1 when two do (of 48); match is, per builder,
2 when the answer matches the product and 1 when one main part does (of 144).
This module models one judgment and the pair of judgments the file keeps.

Each set of answers is judged twice: the record keeps both scores, and the
report prints the lower (GEN-R40). The judge's instruction and model are
fixed with the question set and travel with it; a differently-worded judge is
a different set. Nothing here reads the specification or the product — the
judge session answers against them, and this module counts, validates and
keeps what it reports. So it opens no file and names no engine (the core
depends on contracts, never on concrete adapters, ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass

#: How agreement scales, per question: full agreement is worth 2 (GEN-R40).
AGREEMENT_PER_QUESTION = 2

#: How match scales, per builder and question: a full match is worth 2.
MATCH_PER_BUILDER_QUESTION = 2

#: How many builders answer one set (GEN-R40: "three blind builders").
BUILDERS = 3


class BlindScoreError(RuntimeError):
    """A judgment cannot be recorded; the message says why."""


@dataclass(frozen=True)
class JudgeScores:
    """One judgment of one set of answers, as the judge reports it (GEN-R40).

    ``settled`` is how many of the set's questions the text fixes; ``agree``
    how many of the pair-wise builder agreements hold; ``match`` how many of
    the builder-by-builder matches with the product hold. The denominators
    come from the question count: settled of them, agreement of
    ``2 * count``, match of ``2 * count * 3``.
    """

    settled: int
    agree: int
    match: int

    def __post_init__(self) -> None:
        """Refuse a score no set of answers can earn: a negative number."""
        for name, value in (("settled", self.settled), ("agree", self.agree), ("match", self.match)):
            if value < 0:
                msg = f"the judge's {name} is {value}, never below zero"
                raise BlindScoreError(msg)

    def for_count(self, question_count: int) -> JudgeScores:
        """Judge this set's count of answers: refuse a score past its bounds.

        Denominators are not stored, so a judgment always states how many it
        scored and a reader bounds it by the set it answered.
        """
        if self.settled > question_count:
            msg = f"settled {self.settled} of {question_count}: more than the questions"
            raise BlindScoreError(msg)
        if self.agree > AGREEMENT_PER_QUESTION * question_count:
            msg = f"agreement {self.agree} of {AGREEMENT_PER_QUESTION * question_count}"
            raise BlindScoreError(msg)
        if self.match > MATCH_PER_BUILDER_QUESTION * question_count * BUILDERS:
            msg = f"match {self.match} of {MATCH_PER_BUILDER_QUESTION * question_count * BUILDERS}"
            raise BlindScoreError(msg)
        return self

    def to_dict(self) -> dict[str, int]:
        """The judgment as the record holds it, one number per score."""
        return {"settled": self.settled, "agree": self.agree, "match": self.match}

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> JudgeScores:
        """Read one judgment back from its recorded numbers, refusing a bad one."""
        try:
            settled = int(str(data.get("settled", -1)))
            agree = int(str(data.get("agree", -1)))
            match = int(str(data.get("match", -1)))
        except (KeyError, TypeError, ValueError) as err:
            msg = f"a judgment has a score that is not a number: {err}"
            raise BlindScoreError(msg) from err
        return cls(settled=settled, agree=agree, match=match)

    def render(self) -> str:
        """The judgment as the record prints it: how many, without the total.

        The report prints ``of`` beside each count and compares pairs; this
        keeps the numbers a caller can render with the set's question count.
        """
        return (
            f"settled by the text {self.settled}; builders agree {self.agree}; "
            f"builders match the product {self.match}"
        )


def lower_of_two(first: int, second: int) -> int:
    """The lower of two judgments, as the report prints it (GEN-R40).

    Each set of answers is judged twice and the file keeps both scores; the
    report compares a version with the one it is read beside, so it prints
    the lower. When the two agree they are equal and either is the lower.
    """
    return min(first, second)


def compare_two(first: JudgeScores, second: JudgeScores) -> JudgeScores:
    """The lower of each score across two judgments (GEN-R40)."""
    return JudgeScores(
        settled=lower_of_two(first.settled, second.settled),
        agree=lower_of_two(first.agree, second.agree),
        match=lower_of_two(first.match, second.match),
    )


__all__ = [
    "AGREEMENT_PER_QUESTION",
    "BUILDERS",
    "MATCH_PER_BUILDER_QUESTION",
    "BlindScoreError",
    "JudgeScores",
    "compare_two",
    "lower_of_two",
]
