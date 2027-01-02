"""The idle groom step as one typed object: the proposer and every part the round may use (issue #4316).

The loop's groom round calls the step to write a proposal, and reads its
optional parts as fields. The parts the model's proposal walk reads sit in
:class:`ServeParts`; this class adds the ones only the core's round uses:
filing trims, closing repeats, joining small issues, drafting a coupling
issue, and taking back a stopped issue. A part left as None is not run, and
a plain proposer callable stands for a step with no parts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.backlog.backlog_groom import ServeParts

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.plan.groom.stopped_groom import ReadStopped, WriteStopped
    from dev_org.model.backlog.backlog_groom import Emit
    from dev_org.model.board.board import BoardIssue

    #: A part that acts on the round's issues and journals through ``emit``.
    RoundPart = Callable[[Sequence[BoardIssue], Emit], object]


@dataclass
class GroomStep(ServeParts):
    """The groom step the loop is handed: the proposal walk's parts and the round's own.

    ``trim``, ``repeats``, ``joins`` and ``coupling`` act on the round's
    issues (issues #3845, #4083, #5775, #4205); ``read_stopped`` and
    ``write_stopped`` take back a stopped issue (issue #4109).
    """

    trim: RoundPart | None = None
    repeats: RoundPart | None = None
    joins: RoundPart | None = None
    coupling: RoundPart | None = None
    read_stopped: ReadStopped | None = None
    write_stopped: WriteStopped | None = None


def step_parts(step: object) -> GroomStep:
    """The step's parts: the step itself, or an empty set for a plain proposer or None."""
    if isinstance(step, GroomStep):
        return step
    return _NO_PARTS


_NO_PARTS = GroomStep(propose=lambda _need: False)
