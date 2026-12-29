"""After a merge, ask what the next agent on the module needs to know (MOD-R7, issue #1459).

An agent learns things while it delivers an issue: a trap in the tests, a
rule the reviewer kept asking for, a command that works. That knowledge is
lost when the session ends. So after a delivery's pull request merges,
dev-org runs one short engine session with the issue, the pull request, its
review comments and the module's agent file and skills, and asks what the
next agent on this module or domain needs to know. The answer is either a
change to one skill or expert file, or "nothing new".

A proposed change is checked before it opens as its own small pull request
labelled ``learning``: it may touch only a skill or an expert, change at most
40 lines, not repeat what another skill already says, keep within the size
limits of MOD-R8 and pass a plain readability check. A skill that would grow
past its limit is refused with a request to split it instead.

The module knows no engine and no forge: the caller hands it a function that
runs one session (prompt in, answer out) and one that records a trace event
(ADR-DEV-012). It reads no files itself; the caller passes their text.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The trace event that records each learning session's outcome.
LEARNED_EVENT = "module.learned"

#: The label a learning pull request carries, so the loop merges it as docs.
LEARNING_LABEL = "learning"

#: The most lines one learning change may add or remove.
MAX_CHANGED_LINES = 40

#: The size limits of MOD-R8 (issue #1461).
SKILL_LIMIT = 120
EXPERT_LIMIT = 60

#: The longest sentence the readability check lets through, in words.
MAX_SENTENCE_WORDS = 30

#: A line shorter than this is too common to count as a repeat.
REPEAT_MIN_CHARS = 30

#: The answer that says there is nothing worth writing down.
NOTHING_NEW = "nothing new"

_SKILL = re.compile(r"^skills/[a-z0-9-]+/SKILL\.md$")
_DOMAIN_EXPERT = re.compile(r"^experts/[a-z0-9-]+\.md$")
_MODULE_EXPERT = re.compile(r"^src/(?:[A-Za-z0-9_]+/)+AGENTS\.md$")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class MergedDelivery:
    """What the learning session is shown about one merged delivery.

    ``files`` maps each repository-relative skill or expert file of the
    module to its current text; ``other_skills`` the rest of the guides, so a
    repeat can be found and a change to one of them is held against its text.
    """

    issue: str
    pull_request: str
    title: str
    review_comments: tuple[str, ...] = ()
    files: Mapping[str, str] = field(default_factory=dict)
    other_skills: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Lesson:
    """One proposed change: a file and its whole new text."""

    path: str
    text: str


@dataclass(frozen=True)
class Outcome:
    """What one learning session came to.

    ``kind`` is ``nothing``, ``proposed`` or ``refused``; ``reasons`` says why
    a change was refused, one sentence each.
    """

    kind: str
    lesson: Lesson | None = None
    reasons: tuple[str, ...] = ()
    changed_lines: int = 0


def prompt(delivery: MergedDelivery) -> str:
    """The instruction for the one short learning session."""
    parts = [
        f"Issue {delivery.issue} was delivered by PR {delivery.pull_request} ({delivery.title}), now merged.",
        "What does the next agent on this module or domain need to know that its files do not say yet?",
        (
            "Answer with the words 'nothing new', or with one JSON object "
            '{"path": "<file>", "text": "<the whole new text of that file>"}.'
        ),
        (
            "Change a skill when the lesson is a reusable task; "
            "change the module or domain expert when it is about that area."
        ),
        f"Change at most {MAX_CHANGED_LINES} lines, and never repeat what another skill already says.",
    ]
    if delivery.review_comments:
        parts.append("Review comments:\n" + "\n".join(f"- {c}" for c in delivery.review_comments))
    if delivery.other_skills:
        parts.append(
            "You may also read and change one of these files:\n" + "\n".join(sorted(delivery.other_skills))
        )
    for path, text in delivery.files.items():
        parts.append(f"--- {path} ---\n{text}")
    return "\n\n".join(parts)


def parse(answer: str) -> Lesson | None:
    """The lesson an answer proposes, or None for "nothing new" or an unreadable answer."""
    text = answer.strip()
    if not text or text.lower().strip(" .\"'") == NOTHING_NEW:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("path"), str) or not isinstance(data.get("text"), str):
        return None
    return Lesson(path=data["path"].strip().removeprefix("./"), text=data["text"])


def changed_lines(before: str, after: str) -> int:
    """How many lines a change adds or removes."""
    diff = difflib.ndiff(before.splitlines(), after.splitlines())
    return sum(1 for line in diff if line[:2] in {"+ ", "- "})


def _added(before: str, after: str) -> list[str]:
    old = set(before.splitlines())
    return [line for line in after.splitlines() if line not in old]


def _long_sentences(lines: list[str]) -> list[str]:
    prose = " ".join(line.strip() for line in lines if line.strip() and not line.startswith(("```", "    ")))
    return [s for s in _SENTENCE_END.split(prose) if len(s.split()) > MAX_SENTENCE_WORDS]


def _is_guide(path: str) -> bool:
    return any(kind.match(path) for kind in (_SKILL, _DOMAIN_EXPERT, _MODULE_EXPERT))


def _too_many_changes(before: str, after: str) -> list[str]:
    count = changed_lines(before, after)
    if count <= MAX_CHANGED_LINES:
        return []
    return [f"the change touches {count} lines, more than {MAX_CHANGED_LINES}"]


def _too_long(lesson: Lesson) -> list[str]:
    limit, advice = EXPERT_LIMIT, ""
    if _SKILL.match(lesson.path):
        limit, advice = SKILL_LIMIT, "; split the skill instead"
    size = len(lesson.text.splitlines())
    if size <= limit:
        return []
    return [f"{lesson.path} would hold {size} lines, more than {limit}{advice}"]


def _repeats(path: str, added: list[str], other_skills: Mapping[str, str]) -> list[str]:
    """One reason for each other skill that already holds an added line."""
    telling = {line.strip() for line in added if len(line.strip()) >= REPEAT_MIN_CHARS}
    return [
        f"the change repeats what {other} already says"
        for other, text in other_skills.items()
        if other != path and not telling.isdisjoint(line.strip() for line in text.splitlines())
    ]


def _hard_to_read(added: list[str]) -> list[str]:
    return [f"a sentence has more than {MAX_SENTENCE_WORDS} words: {s[:60]}" for s in _long_sentences(added)]


def _text_now(path: str, delivery: MergedDelivery) -> str:
    """The guide's text before the change, whether or not the session was shown it whole."""
    return delivery.files.get(path, delivery.other_skills.get(path, ""))


def check(lesson: Lesson, delivery: MergedDelivery) -> list[str]:
    """Why a proposed change may not open as a learning pull request; empty when it may."""
    if not _is_guide(lesson.path):
        return [f"{lesson.path} is neither a skill nor an expert file"]
    before = _text_now(lesson.path, delivery)
    added = _added(before, lesson.text)
    return [
        *_too_many_changes(before, lesson.text),
        *_too_long(lesson),
        *_repeats(lesson.path, added, delivery.other_skills),
        *_hard_to_read(added),
    ]


def learn(
    delivery: MergedDelivery,
    ask: Callable[[str], str],
    record: Callable[[str, dict[str, object]], None],
) -> Outcome:
    """Run the learning session for one merged delivery and record its outcome.

    ``ask`` runs one short engine session; ``record`` writes a trace event.
    A ``proposed`` outcome carries the lesson the caller opens as its own
    pull request labelled ``learning``.
    """
    lesson = parse(ask(prompt(delivery)))
    count = changed_lines(_text_now(lesson.path, delivery), lesson.text) if lesson else 0
    if lesson is None or not count:
        outcome = Outcome(kind="nothing")
    else:
        reasons = tuple(check(lesson, delivery))
        kind = "refused" if reasons else "proposed"
        outcome = Outcome(kind=kind, lesson=lesson, reasons=reasons, changed_lines=count)
    record(
        LEARNED_EVENT,
        {
            "issue": delivery.issue,
            "pull_request": delivery.pull_request,
            "outcome": outcome.kind,
            "path": outcome.lesson.path if outcome.lesson else None,
            "changed_lines": outcome.changed_lines,
            "reasons": list(outcome.reasons),
            "label": LEARNING_LABEL if outcome.kind == "proposed" else None,
        },
    )
    return outcome
