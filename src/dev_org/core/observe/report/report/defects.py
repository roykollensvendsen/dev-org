"""Specification defects: the running record of what the text did not give.

The specification gets better each round because what a builder needed and
the text did not give is kept, not forgotten (GEN-R5). This module is that
keeping: it models one defect, records them into an iteration's list, and
numbers each one on from the report before (GEN-R10, GEN-R11).

A defect has five parts, exactly as GEN-R11 names them: a number, a place
in the specification or the word ``missing``, what was needed, how it was
found, and a state that is ``open`` or ``fixed in <version>``. The list for
one iteration is kept in ``iterations/<n>/defects.json`` (GEN-R10).

Seven sources give defects. Two come from a delivery (GEN-R10): the
operator answering or saying something into it, and a builder that needed
the old source asking for it. Five come from the wider record (GEN-R12): a
blind question the text does not settle, a blind question settled in a way
the product does not follow, two builders making different things from one
text, a built example that stops passing, and a rule that cannot be carried
out or is contradicted. :class:`DefectRecorder` names each as a method.

This module reads and writes its own folder and nothing else. It opens no
issue, changes no specification, and names no engine or adapter (the core
depends on contracts, never on concrete adapters, ADR-DEV-012). Turning a
recorded defect into a proposal that changes the text is
:mod:`dev_org.core.observe.report.report.proposals` and the owner's approval; recording one never
changes the text by itself.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.observe.log.log import LogRecord

#: The word that stands for "the specification gives no place to point at"
#: (GEN-R11). A defect whose place is this word says the text is silent.
MISSING: Final = "missing"

#: The schema marker a defects file carries (GEN-R10 keeps the list in it).
DEFECTS_SCHEMA: Final = "dev-org.defects.v1"

#: A state is ``open`` or ``fixed in <version>`` (GEN-R11).
_STATE_OPEN: Final = "open"
_STATE_FIXED = re.compile(r"^fixed in \S")


class DefectError(RuntimeError):
    """A defect cannot be recorded or read; the message says why."""


@dataclass(frozen=True)
class Defect:
    """One defect as GEN-R11 names it: five parts, no more.

    ``number`` runs on from the report before and is never reused.
    ``place`` is a place in the specification or the word ``missing``.
    ``needed`` is what was needed. ``found_by`` is how it was found.
    ``state`` is ``open`` or ``fixed in <version>``.
    """

    number: int
    place: str
    needed: str
    found_by: str
    state: str = _STATE_OPEN

    def __post_init__(self) -> None:
        """Refuse a part the record cannot stand with."""
        if self.number < 1:
            msg = f"defect number is {self.number}, not a count from one"
            raise DefectError(msg)
        for name, value in (
            ("place", self.place),
            ("needed", self.needed),
            ("found by", self.found_by),
        ):
            if not value.strip():
                msg = f"a defect's {name} is empty; the record keeps none empty"
                raise DefectError(msg)
        if self.state != _STATE_OPEN and not _STATE_FIXED.match(self.state):
            msg = f"state {self.state!r} is not 'open' or 'fixed in <version>'"
            raise DefectError(msg)

    def is_open(self) -> bool:
        """Whether the defect is still open (not fixed in a version)."""
        return self.state == _STATE_OPEN

    def to_dict(self) -> dict[str, object]:
        """The defect as the JSON record holds it."""
        return {
            "number": self.number,
            "place": self.place,
            "needed": self.needed,
            "found_by": self.found_by,
            "state": self.state,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> Defect:
        """Read one defect back, refusing a part that is missing or wrong."""
        try:
            number = int(str(data["number"]))
        except (KeyError, TypeError, ValueError) as err:
            msg = f"a defect has no number to read: {err}"
            raise DefectError(msg) from err
        place = str(data.get("place", ""))
        needed = str(data.get("needed", ""))
        found_by = str(data.get("found_by", ""))
        state = str(data.get("state", _STATE_OPEN))
        return cls(number=number, place=place, needed=needed, found_by=found_by, state=state)

    def render(self) -> str:
        """The defect as GEN-E6 reads it: one labelled line per part."""
        lines = [
            f"defect {self.number}   place      {self.place}",
            f"            needed     {self.needed}",
            f"            found by   {self.found_by}",
            f"            state      {self.state}",
        ]
        return "\n".join(lines)

    def one_line(self) -> str:
        """The defect as the report prints it: one line (GEN-R11)."""
        return f"defect {self.number}  {self.place}  {self.needed}  ({self.state})"


@dataclass
class DefectLog:
    """One iteration's defects, numbered on from the report before.

    ``carry_base`` is the highest number the report before used; the first
    defect this log records takes the number after it (GEN-R11). A log read
    back from a file carries its own numbers, so ``carry_base`` stays zero
    and ``next_number`` runs on from the last one it holds.
    """

    iteration: int
    defects: list[Defect] = field(default_factory=list)
    carry_base: int = 0

    @property
    def next_number(self) -> int:
        """The number the next recorded defect takes (GEN-R11)."""
        own = max((defect.number for defect in self.defects), default=0)
        return max(own, self.carry_base) + 1

    def open_defects(self) -> list[Defect]:
        """The defects still open, in the order they were recorded."""
        return [defect for defect in self.defects if defect.is_open()]

    def record(self, *, place: str, needed: str, found_by: str, state: str = _STATE_OPEN) -> Defect:
        """Record one defect with the next number and return it (GEN-R10)."""
        defect = Defect(
            number=self.next_number,
            place=place,
            needed=needed,
            found_by=found_by,
            state=state,
        )
        self.defects.append(defect)
        return defect

    def mark_fixed(self, number: int, version: str) -> Defect:
        """Set one defect's state to ``fixed in <version>`` and return it."""
        if not version.strip():
            msg = "a defect fixed in a version needs the version named"
            raise DefectError(msg)
        for index, defect in enumerate(self.defects):
            if defect.number == number:
                fixed = replace(defect, state=f"fixed in {version}")
                self.defects[index] = fixed
                return fixed
        msg = f"defect {number} is not in iteration {self.iteration}'s list"
        raise DefectError(msg)

    def to_dict(self) -> dict[str, object]:
        """The whole list as the JSON record holds it (GEN-R10)."""
        return {
            "schema": DEFECTS_SCHEMA,
            "iteration": self.iteration,
            "defects": [defect.to_dict() for defect in self.defects],
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> DefectLog:
        """Read one iteration's list back, refusing a shape it cannot hold."""
        schema = str(data.get("schema", ""))
        if schema != DEFECTS_SCHEMA:
            msg = f"a defects file carries schema {schema!r}, not {DEFECTS_SCHEMA!r}"
            raise DefectError(msg)
        iteration = int(str(data.get("iteration", "0")))
        raw = data.get("defects", [])
        if not isinstance(raw, list):
            msg = "a defects file's defects are not a list"
            raise DefectError(msg)
        defects = [Defect.from_dict(dict(item)) for item in raw]
        return cls(iteration=iteration, defects=defects)

    def render(self) -> str:
        """Every defect as GEN-E6 reads it, one block after another."""
        if not self.defects:
            return f"Iteration {self.iteration}: no specification defects recorded."
        blocks = [defect.render() for defect in self.defects]
        header = f"Iteration {self.iteration}: {len(self.defects)} specification defects"
        return header + "\n" + "\n\n".join(blocks) + "\n"


class DefectStore:
    """Reads and writes ``iterations/<n>/defects.json`` under one root.

    The root is the repository whose board holds the iteration's slices (for
    a build, the new one; GEN-R6). The store writes back to these files and
    to no other place; it opens no issue and changes no specification.
    """

    def __init__(self, root: str | Path) -> None:
        """Bind the store to the repository root that holds ``iterations/``."""
        self.root = Path(root)

    def path_for(self, iteration: int) -> Path:
        """The file one iteration's defect list lies in (GEN-R10)."""
        return self.root / "iterations" / str(iteration) / "defects.json"

    def load(self, iteration: int) -> DefectLog:
        """Read one iteration's list, or an empty one when none is saved."""
        path = self.path_for(iteration)
        if not path.exists():
            return DefectLog(iteration=iteration)
        data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
        return DefectLog.from_dict(data)

    def save(self, log: DefectLog) -> None:
        """Write one iteration's list to its file, making the folder."""
        path = self.path_for(log.iteration)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(log.to_dict(), indent=2) + "\n", encoding="utf-8")


def continuation_base(store: DefectStore, iteration: int) -> int:
    """The highest number the report before used, so this one runs on (GEN-R11).

    The report before is the newest earlier iteration that recorded a defect
    (for iteration 1 of a build, the baseline is iteration 0). Its highest
    number is where this iteration's numbering starts after.
    """
    for earlier in range(iteration - 1, -1, -1):
        log = store.load(earlier)
        if log.defects:
            return max(defect.number for defect in log.defects)
    return 0


def open_defect_log(store: DefectStore, iteration: int) -> DefectLog:
    """The iteration's list, numbered on from the report before (GEN-R11).

    A list already under way is returned as it stands, so recording goes on
    where it stopped. A fresh list is seeded with the report before's highest
    number, so its first defect runs on from there.
    """
    existing = store.load(iteration)
    if existing.defects:
        return existing
    return DefectLog(iteration=iteration, carry_base=continuation_base(store, iteration))


def record_step_in_defects(
    *,
    records: Sequence[LogRecord],
    recorder: DefectRecorder,
) -> int:
    """Record one defect for each step-in the recorded delivery carried.

    GEN-R10 names the two sources a delivery gives: the operator answered or
    said something into it, and a builder that needed the old source asked
    for it. This is the accounting that turns a played delivery's own log
    records into defects: each ``operator.said`` and each non-approval
    ``operator.answered`` is one defect, place ``missing``, needed the
    operator's words, found by the question's issue and attempt. An
    ``operator.asked`` for the old source is a builder's ask and a defect
    too. Anything else, and every approval, is not a step-in (GEN-R25) and
    records nothing.

    The recorder owns numbering (on from the report before) and where the
    list is saved; this function only names the sources. Returns how many
    defects it recorded.
    """
    return sum(_record_step_in(record, recorder) for record in records)


def _record_step_in(record: LogRecord, recorder: DefectRecorder) -> bool:
    """Record the one defect this record gives, if any, and say whether it gave one."""
    if record.event_type == "operator.said":
        _record_operator_words(record, recorder, otherwise="the operator said something")
        return True
    if _is_step_in_answer(record):
        _record_operator_words(record, recorder, otherwise="the operator answered")
        return True
    if record.event_type == "operator.asked" and _asks_for_old_source(record):
        recorder.record_builder_old_source(
            needed="the old source",
            found_by=f"a builder asked on #{record.issue}, attempt {record.attempt}",
        )
        return True
    return False


def _is_step_in_answer(record: LogRecord) -> bool:
    """Whether the record is an answer on an issue that is not an approval (GEN-R25)."""
    return (
        record.event_type == "operator.answered"
        and record.payload.get("kind") != "approval"
        and record.issue is not None
    )


def _record_operator_words(record: LogRecord, recorder: DefectRecorder, *, otherwise: str) -> None:
    """Record the operator's words as one defect, or ``otherwise`` when the record has none."""
    recorder.record_operator_step_in(
        needed=str(record.payload.get("text") or record.text or otherwise),
        issue=record.issue,
        attempt=record.attempt,
    )


_OLD_SOURCE_WORDS = ("old source", "old repository", "the old repo")


def _asks_for_old_source(record: LogRecord) -> bool:
    """Whether an ``operator.asked`` record is a builder asking for the old source (GEN-R16)."""
    asks = str(record.payload.get("asks") or "")
    lower = " ".join(asks.split()).lower()
    return not lower or any(word in lower for word in _OLD_SOURCE_WORDS)


@dataclass
class DefectRecorder:
    """Records one defect each time a source gives one (GEN-R10, GEN-R12).

    The recorder holds one iteration's :class:`DefectLog` and names each of
    the seven sources as a method. Each method records exactly one defect
    with the place, what was needed, and how it was found the source gives;
    the number runs on from the report before. Recording changes nothing
    else: no issue opens, no specification changes.
    """

    log: DefectLog

    def record_operator_step_in(
        self, *, needed: str, issue: int | None = None, attempt: int | None = None
    ) -> Defect:
        """The operator answered or said something into a delivery (GEN-R10).

        A question and its answer are one defect: the place is ``missing``,
        what was needed is the question or the operator's words, and how it
        was found names the question's issue and attempt when they are known.
        """
        found_by = (
            f"a question on #{issue}, attempt {attempt}"
            if issue is not None and attempt is not None
            else "the operator stepped into a delivery"
        )
        return self.log.record(place=MISSING, needed=needed, found_by=found_by)

    def record_builder_old_source(self, *, needed: str, found_by: str) -> Defect:
        """A builder that needed the old source asked for it (GEN-R10, GEN-R16).

        The builder reads only the new repository, so needing the old source
        is the text not giving what the build needed: place ``missing``.
        """
        return self.log.record(place=MISSING, needed=needed, found_by=found_by)

    def record_blind_not_settled(self, *, needed: str, place: str = MISSING) -> Defect:
        """A blind question the text does not settle (GEN-R12)."""
        return self.log.record(
            place=place,
            needed=needed,
            found_by=f"a blind question the text does not settle: {needed}",
        )

    def record_blind_untrue(self, *, needed: str, place: str, detail: str) -> Defect:
        """A blind question settled in a way the product does not follow (GEN-R12)."""
        return self.log.record(
            place=place,
            needed=needed,
            found_by=f"a blind question settled untrue of the product: {detail}",
        )

    def record_builders_diverge(self, *, needed: str, place: str, detail: str) -> Defect:
        """Two builders made different things from one text (GEN-R12)."""
        return self.log.record(
            place=place,
            needed=needed,
            found_by=f"two builders made different things from one text: {detail}",
        )

    def record_example_broken(self, *, needed: str, place: str) -> Defect:
        """A built example stops passing (GEN-R12)."""
        return self.log.record(
            place=place,
            needed=needed,
            found_by=f"a built example stopped passing: {needed}",
        )

    def record_rule_infeasible(self, *, needed: str, place: str, detail: str) -> Defect:
        """A rule cannot be carried out, or the text contradicts it (GEN-R12)."""
        return self.log.record(
            place=place,
            needed=needed,
            found_by=f"a rule cannot be carried out or is contradicted: {detail}",
        )


__all__ = [
    "DEFECTS_SCHEMA",
    "MISSING",
    "Defect",
    "DefectError",
    "DefectLog",
    "DefectRecorder",
    "DefectStore",
    "continuation_base",
    "open_defect_log",
    "record_step_in_defects",
]
