"""The blind-builder question sets, the set ``blind-1`` first and stable (GEN-R41).

Before a version is frozen, three blind builders answer the questions of the
annex from the specification alone, and a fourth session judges their answers
(GEN-R40). This module is the keeping of the questions: the one set everyone
compares, named ``blind-1``, copied word for word from the annex of the
iterations page. Scores compare only while the set stays as it is, so the set
is a named, frozen constant here and nothing ever edits it (GEN-R41).

A changed set is a new name and its own baseline, never a silent edit of
``blind-1``. A second set can be kept outside the repository — its questions
printed beside the first — and asked too. This module reads such a set from a
file with the same shape, so the program can ask a set that is not part of
the text. The two instructions the sessions act on, for the builder and for
the judge, and the model the judge runs with, are fixed with the set so a
judgment in one iteration compares with one in the next (GEN-R40).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

#: The named set everyone compares (GEN-R41): scores change meaning only when
#: this name changes, because a changed set is a new baseline.
QUESTION_SET_NAME = "blind-1"

#: The number of questions the annex asks (GEN-R40, "the 24 questions").
QUESTION_COUNT = 24

#: The schema a question-set file carried outside the repository carries.
QUESTION_SET_SCHEMA = "dev-org.question-set.v1"

#: The instruction a blind builder gets, shortened from the annex (GEN-R40).
BUILDER_INSTRUCTION = (
    "Answer as if you had to commit to exact strings, names and layouts. "
    "Mark an answer SPEC with the place when the text settles it, or GUESS. "
    'Never answer "unspecified" without a guess.'
)

#: The instruction the judge scores by, shortened from the annex (GEN-R40).
JUDGE_INSTRUCTION = (
    "A judge gives three scores. Settled: one point for each question the "
    "text fixes. Agreement: 2 when all three builders match, 1 when two do. "
    "Match: for each builder, 2 when the answer matches the product, 1 when "
    "one main part does. The questions keep their old words, and 77 stands "
    "for any issue."
)

#: The model the judge runs with, fixed with the set so scores compare (GEN-R40).
#: A judge that runs with a different model is a different set: a new name and
#: a new baseline, never a silent change to this one.
JUDGE_MODEL = "deepseek-v4-flash"


@dataclass(frozen=True)
class Question:
    """One question of a set, word for word as the annex gives it.

    ``number`` is ``Q01`` to ``Q24``, ``category`` the surface it is about,
    and ``text`` the question a builder answers. Every part is English and
    stable; a changed text is a changed set.
    """

    number: str
    category: str
    text: str

    def __post_init__(self) -> None:
        """Refuse a question the record cannot stand with."""
        if not self.number.startswith("Q"):
            msg = f"a question number is {self.number!r}, not Q01..Q<count>"
            raise ValueError(msg)
        if not self.category.strip():
            msg = "a question's category is empty"
            raise ValueError(msg)
        if not self.text.strip():
            msg = "a question's text is empty"
            raise ValueError(msg)

    def to_dict(self) -> dict[str, str]:
        """The question as a question-set file holds it."""
        return {"number": self.number, "category": self.category, "text": self.text}

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> Question:
        """Read one question back from its file shape."""
        return cls(
            number=str(data.get("number", "")),
            category=str(data.get("category", "")),
            text=str(data.get("text", "")),
        )


@dataclass(frozen=True)
class QuestionSet:
    """One named set of questions a blind builder answers.

    ``name`` is the set's identity: scores compare only between runs that used
    the same name. ``questions`` is the set's texts, in number order. The two
    instructions and the judge's model travel with the set so every session
    acts on the same words (GEN-R40, GEN-R41).
    """

    name: str
    questions: tuple[Question, ...]
    builder_instruction: str = BUILDER_INSTRUCTION
    judge_instruction: str = JUDGE_INSTRUCTION
    judge_model: str = JUDGE_MODEL

    def __post_init__(self) -> None:
        """Refuse a set without its stable identity."""
        if not self.name.strip():
            msg = "a question set has no name"
            raise ValueError(msg)
        if not self.questions:
            msg = f"the question set {self.name!r} has no questions"
            raise ValueError(msg)

    def count(self) -> int:
        """How many questions the set asks (24 for ``blind-1``)."""
        return len(self.questions)


#: The questions of the annex, numbered Q01..Q24, frozen word for word (GEN-R41).
#: Each text is one string (adjacent literals) so the recorded question is
#: exactly what the annex prints, spaces included.
_ANNEX_QUESTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "Q01",
        "Command line",
        (
            "The operator wants to know what the organization is doing right now. "
            "Which command do they type? Write the command and the complete output "
            "you expect when one delivery is in progress, one issue waits on CI, and "
            "two issues are ready but not started."
        ),
    ),
    ("Q02", "Command line", "List every command of the command-line tool: name plus a one-line purpose."),
    (
        "Q03",
        "Command line",
        (
            "How does the operator start continuous work on the board, and how do they "
            "stop it gracefully? Give the exact commands."
        ),
    ),
    (
        "Q04",
        "Command line",
        (
            "A read command cannot reach the durable event log. What exactly does it "
            "print, and what is its exit code?"
        ),
    ),
    (
        "Q05",
        "Command line",
        (
            "The operator asks for work but no issue is eligible. What exactly is "
            "printed, and what is the exit code?"
        ),
    ),
    (
        "Q06",
        "Event log",
        (
            "Write the exact lines the log view prints for one successful delivery, from "
            "the moment the issue is picked until its pull request is merged: columns, "
            "event names, order."
        ),
    ),
    ("Q07", "Event log", "List every event type name the log can contain."),
    (
        "Q08",
        "Event log",
        (
            "How does the operator look back at one finished delivery? Give the exact "
            "command and an example of its output."
        ),
    ),
    (
        "Q09",
        "tmux",
        (
            "A delivery of GitHub issue 77 is running. What is its tmux session called, "
            "and what do its panes show (layout and content)?"
        ),
    ),
    (
        "Q10",
        "tmux",
        (
            "How does the operator move between running deliveries in tmux, and how do "
            "they attach and detach without disturbing the work? Keys or commands."
        ),
    ),
    (
        "Q11",
        "tmux",
        (
            "Which states can a delivery be in on the tmux overview, and which colour or "
            "mark shows each state?"
        ),
    ),
    (
        "Q12",
        "Voice from the phone",
        (
            'From the phone, by voice, the operator asks: "What is dev-org working on?" '
            "Which component answers, through which interface, and what is read back, "
            "word for word?"
        ),
    ),
    (
        "Q13",
        "Voice from the phone",
        (
            "Can the operator steer a running delivery or approve something by voice? "
            "Describe exactly how, including any confirmation step."
        ),
    ),
    (
        "Q14",
        "Board and issues",
        (
            "Write the complete body of a well-formed issue that the organization can pick "
            "up and deliver: every section heading and marker."
        ),
    ),
    (
        "Q15",
        "Board and issues",
        (
            "Which labels or fields decide whether an issue is picked, and in what order "
            "are eligible issues picked?"
        ),
    ),
    (
        "Q16",
        "Board and issues",
        ("What are the status columns of the board, and what moves an issue from one to the next?"),
    ),
    (
        "Q17",
        "Board and issues",
        (
            'What is a "slice"? How big may it be, and what happens when a delivery '
            "cannot finish within its budget?"
        ),
    ),
    (
        "Q18",
        "Commits and pull requests",
        "What is the name of the working branch for the delivery of issue 77?",
    ),
    (
        "Q19",
        "Commits and pull requests",
        ("Write one example commit message (subject and body) exactly as a delivery should produce it."),
    ),
    (
        "Q20",
        "Commits and pull requests",
        (
            "Write the title and the complete body of the pull request the delivery "
            "opens: every section heading."
        ),
    ),
    (
        "Q21",
        "Commits and pull requests",
        "Who merges a pull request, and when? What makes a pull request a draft?",
    ),
    (
        "Q22",
        "Operation",
        (
            "Which limits apply to one delivery (time, attempts, size), and what does the "
            "operator see when one is exceeded?"
        ),
    ),
    (
        "Q23",
        "Operation",
        (
            "Which agent engine and model run a delivery by default, and how does the "
            "operator choose another for one delivery?"
        ),
    ),
    (
        "Q24",
        "Operation",
        (
            "Where on the operator's machine do the credentials and configuration for a "
            "real delivery live? Give paths and file names."
        ),
    ),
)

#: The set everyone compares, frozen as the annex prints it (GEN-R41).
BLIND_1 = QuestionSet(
    name=QUESTION_SET_NAME,
    questions=tuple(Question(number=n, category=c, text=t) for n, c, t in _ANNEX_QUESTIONS),
)


def questions(set_name: str = QUESTION_SET_NAME) -> tuple[Question, ...]:
    """The questions of one named set, or an error when the name is unknown."""
    if set_name == QUESTION_SET_NAME:
        return BLIND_1.questions
    msg = f"there is no question set named {set_name!r}"
    raise ValueError(msg)


def question_numbers(set_name: str = QUESTION_SET_NAME) -> tuple[str, ...]:
    """The numbers of a set's questions, in order (Q01..Q24 for ``blind-1``)."""
    return tuple(question.number for question in questions(set_name))


def load_external_set(path: str | Path) -> QuestionSet:
    """Read a question set kept outside the repository (GEN-R41).

    The file carries the schema ``dev-org.question-set.v1`` and a ``name`` and
    a ``questions`` list of ``{number, category, text}``, the same shape this
    module writes for its own set. A set read from outside the text keeps its
    own name and its own baseline; it never borrows ``blind-1``'s name.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        msg = "a question-set file must be a JSON object"
        raise TypeError(msg)
    schema = data.get("schema")
    if schema != QUESTION_SET_SCHEMA:
        msg = f"a question-set file carries schema {schema!r}, not {QUESTION_SET_SCHEMA!r}"
        raise ValueError(msg)
    name = str(data.get("name", ""))
    raw = data.get("questions", [])
    if not isinstance(raw, list) or not raw:
        msg = "a question-set file must list its questions"
        raise ValueError(msg)
    parsed = tuple(Question.from_dict(dict(item)) for item in raw)
    builder = str(data.get("builder_instruction", BUILDER_INSTRUCTION))
    judge = str(data.get("judge_instruction", JUDGE_INSTRUCTION))
    model = str(data.get("judge_model", JUDGE_MODEL))
    return QuestionSet(
        name=name,
        questions=parsed,
        builder_instruction=builder,
        judge_instruction=judge,
        judge_model=model,
    )


__all__ = [
    "BLIND_1",
    "BUILDER_INSTRUCTION",
    "JUDGE_INSTRUCTION",
    "JUDGE_MODEL",
    "QUESTION_COUNT",
    "QUESTION_SET_NAME",
    "QUESTION_SET_SCHEMA",
    "Question",
    "QuestionSet",
    "load_external_set",
    "question_numbers",
    "questions",
]
