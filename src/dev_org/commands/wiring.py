"""The delivery wiring, handed to the commands by the command line (issue #5403).

Three commands need one thing each from the delivery wiring, the module that
puts a delivery's parts together: the one-look start reads its pause and its
delivery run, the sandbox run its journal, and the dry run the seams of a
rented place's checks. Importing the wiring made every change to it reach
them. The command line, where the program is put together, hands the wiring
in once here instead, and the commands read it at call time.

The one-look start also needs the attempt parts the look wiring builds; the
command line hands those in here as well (issue #5427).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import types

    from dev_org.commands.work_groom import GroomParts
    from dev_org.loop_control.start import AttemptParts

__all__ = [
    "attempt_parts",
    "delivery_wiring",
    "groom_parts",
    "hand_in",
    "hand_in_attempt_parts",
    "hand_in_groom_parts",
]

_handed: list[types.ModuleType] = []
_parts: list[AttemptParts] = []
_groom: list[GroomParts] = []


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
