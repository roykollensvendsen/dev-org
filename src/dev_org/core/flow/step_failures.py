"""Tell a failed dev-org step from an engine that stopped early (issue #2236).

On 20 December issue #2020 failed seven times with "could not take the
changelog edit out of the delivery: ... pathspec ... did not match": a step
dev-org runs after the engine finished. The flow diagnosis counted each as
the engine stopping early, because it never read the end reason. This module
reads it: a reason that names a dev-org step gives that step's name, and the
same step failing the same way several times in a row is a repeat.
"""

from __future__ import annotations

import re

#: The finding kind for a dev-org step that failed after the engine finished.
STEP_FAILS = "step-fails"

#: The same step failing the same way this many times in a row holds the issue.
REPEATS = 3

#: A delivery step's own failure message: ``could not <step>: <detail>``.
_COULD_NOT = re.compile(r"^could not ([^:]{3,80}):", re.IGNORECASE)

#: The runner's own error, named in the reason when a step raised it.
_DELIVERY_ERROR = re.compile(r"\bDeliveryError\b")

#: Parts of a reason that differ between runs but not between causes.
_NOISE = re.compile(r"\b[0-9a-f]{7,40}\b|\d+")


def step_of(reason: str) -> str | None:
    """The dev-org step a delivery's end reason names, or ``None`` when it names none."""
    text = reason.strip()
    if match := _COULD_NOT.match(text):
        return match.group(1).strip()
    if _DELIVERY_ERROR.search(text):
        return "runner"
    return None


def same_cause(reason: str) -> str:
    """The reason with its run-specific numbers and hashes taken out, for comparing ends."""
    return _NOISE.sub("#", reason.strip())


def repeated(causes: list[tuple[str, str]], times: int = REPEATS) -> bool:
    """Whether the last ``times`` causes, oldest first, are one step with one reason."""
    tail = causes[-times:]
    return len(tail) >= times and len(set(tail)) == 1


__all__ = ["REPEATS", "STEP_FAILS", "repeated", "same_cause", "step_of"]
