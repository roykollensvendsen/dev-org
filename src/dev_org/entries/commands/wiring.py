"""The delivery wiring, handed to the commands by the command line (issue #5403).

Three commands need one thing each from the delivery wiring, the module that
puts a delivery's parts together: the one-look start reads its pause and its
delivery run, the sandbox run its journal, and the dry run the seams of a
rented place's checks. Importing the wiring made every change to it reach
them. The command line, where the program is put together, hands the wiring
in once here instead, and the commands read it at call time.

The one-look start also needs the attempt parts the look wiring builds; the
command line hands those in here as well (issue #5427). The work command's
idle groom step, the flow response, the learning step and the merge command
get their ready parts the same way (issue #3322).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import types

    from dev_org.entries.cli.learning_wiring import LearningParts
    from dev_org.entries.commands.flow.flow_lessons import FlowLessonParts
    from dev_org.entries.commands.merge import MergeParts
    from dev_org.entries.commands.work.work_groom import GroomParts
    from dev_org.service.loop.loop_control.start import AttemptParts

__all__ = [
    "attempt_parts",
    "delivery_wiring",
    "flow_lesson_parts",
    "groom_parts",
    "hand_in",
    "hand_in_attempt_parts",
    "hand_in_flow_lesson_parts",
    "hand_in_groom_parts",
    "hand_in_learning_parts",
    "hand_in_merge_parts",
    "learning_parts",
    "merge_parts",
]

_handed: list[types.ModuleType] = []
_parts: list[AttemptParts] = []
_groom: list[GroomParts] = []
_flow_lessons: list[FlowLessonParts] = []
_learning: list[LearningParts] = []
_merge: list[MergeParts] = []


def hand_in_attempt_parts(parts: AttemptParts) -> None:
    """Keep ``parts`` as the attempt parts the commands read; a later hand-in replaces them."""
    _parts[:] = [parts]


def attempt_parts() -> AttemptParts:
    """The attempt parts the command line handed in, or ``RuntimeError`` before it has."""
    if not _parts:
        msg = "the attempt parts were not handed in; dev_org.cli hands them in when it loads"
        raise RuntimeError(msg)
    return _parts[0]


def hand_in(wiring: types.ModuleType) -> None:
    """Keep ``wiring`` as the delivery wiring the commands read; a later hand-in replaces it."""
    _handed[:] = [wiring]


def delivery_wiring() -> types.ModuleType:
    """The delivery wiring the command line handed in, or ``RuntimeError`` before it has."""
    if not _handed:
        msg = "the delivery wiring was not handed in; dev_org.cli hands it in when it loads"
        raise RuntimeError(msg)
    return _handed[0]


def hand_in_groom_parts(parts: GroomParts) -> None:
    """Keep ``parts`` as the idle groom parts the work command reads; a later hand-in replaces them."""
    _groom[:] = [parts]


def groom_parts() -> GroomParts:
    """The idle groom parts the command line handed in, or ``RuntimeError`` before it has."""
    if not _groom:
        msg = "the groom parts were not handed in; dev_org.cli hands them in when it loads"
        raise RuntimeError(msg)
    return _groom[0]


def hand_in_flow_lesson_parts(parts: FlowLessonParts) -> None:
    """Keep ``parts`` as the flow response parts the work command reads; a later hand-in replaces them."""
    _flow_lessons[:] = [parts]


def flow_lesson_parts() -> FlowLessonParts:
    """The flow response parts the command line handed in, or ``RuntimeError`` before it has."""
    if not _flow_lessons:
        msg = "the flow lesson parts were not handed in; dev_org.cli hands them in when it loads"
        raise RuntimeError(msg)
    return _flow_lessons[0]


def hand_in_learning_parts(parts: LearningParts) -> None:
    """Keep ``parts`` as the learning step's parts the merge step reads; a later hand-in replaces them."""
    _learning[:] = [parts]


def learning_parts() -> LearningParts:
    """The learning step's parts the command line handed in, or ``RuntimeError`` before it has."""
    if not _learning:
        msg = "the learning parts were not handed in; dev_org.cli hands them in when it loads"
        raise RuntimeError(msg)
    return _learning[0]


def hand_in_merge_parts(parts: MergeParts) -> None:
    """Keep ``parts`` as the merge command's door; a later hand-in replaces it."""
    _merge[:] = [parts]


def merge_parts() -> MergeParts:
    """The merge command's parts the command line handed in, or ``RuntimeError`` before it has."""
    if not _merge:
        msg = "the merge parts were not handed in; dev_org.cli hands them in when it loads"
        raise RuntimeError(msg)
    return _merge[0]
