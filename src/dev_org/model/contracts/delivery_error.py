"""The errors a delivery raises when it stops, low enough for every layer to raise.

It sits among the shared core modules and imports none of them, so a gateway read
that stops a delivery (the board read, issue #1867) can raise it without
importing the delivery runner above it. ``dev_org.core.delivery.steps.delivery.errors``
offers the same class under its old name.

The refusal of a delivery that never started, and its diagnosis, sit here for
the same reason: the board loop can recognise one without importing the runner
(issue #2819). ``dev_org.core.delivery.steps.delivery`` offers both under their old names.

Each kind of delivery error here is a way a delivery stops, so a new kind comes
with its row in the delivery runner's table of kill tests (RUN-R2, issue #6867).
"""

from __future__ import annotations

from dataclasses import dataclass


class DeliveryError(RuntimeError):
    """The delivery did not complete; the message says where it stopped.

    ``reason`` is the failure's code the loop reads off the exception
    (t-GH-752): a code in the loop's deterministic set parks the issue with a
    named ``loop.parked``, a transient code earns a retry, and ``None`` (the
    default) leaves the failure exactly as it was before. Only a delivery that
    wants the loop to tell one failure from another names it.
    """

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        """Bind the message and the optional reason code the loop may read."""
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class DeliveryRefusal:
    """A refused delivery's full diagnosis: the error, the why, and the next step.

    This is the plain-data contract a refused delivery carries (t-GH-615). The
    best-effort loop and its views used to report a refused delivery with only
    its short ``error`` (``loop.failed: no engine key is set``), while the
    actionable ``why`` (the missing provider line / file / cause) and ``next``
    (the exact command or edit) went to a log nobody reads by default. An
    operator must get the same one-glance answer the entry already formats, so
    the three fields travel together: ``error`` is the short line, ``why`` is
    the cause (the missing provider line/file, the unnamed model), and ``next``
    is the exact command or edit that fixes it. ``external_id`` names the issue
    refused (``GH-<n>``), empty when the refusal is not about one issue (an
    unreadable board).
    """

    error: str
    why: str
    next: str
    external_id: str = ""

    def to_dict(self) -> dict[str, str]:
        """The diagnosis as a JSON-ready object, for a trace event's payload."""
        return {"error": self.error, "why": self.why, "next": self.next}


class DeliveryRefusedError(DeliveryError):
    """The delivery was refused before it ran, carrying its full diagnosis.

    Raised by the delivery entry for a refusal an operator can act on (an
    unnamed model/provider, a missing or unreadable engine platform key, a
    missing project setting, an unreadable board). The caller decides what to
    do with the refusal (ADR-DEV-012): the loop journals the three fields on
    ``loop.failed``, a one-shot command prints them and returns code 1. The
    three fields travel as :class:`DeliveryRefusal`, so a refusal is never
    reduced to its short message on the way to the trace.
    """

    def __init__(
        self,
        error: str,
        why: str,
        next: str,  # noqa: A002 - the field is named ``next`` like the trace payload
        external_id: str = "",
        *,
        hub_check: str | None = None,
    ) -> None:
        """Bind the short error, the cause, and the next step.

        ``hub_check`` names the hub check the refusal failed, such as
        ``model``: the hub lacks it for every issue, so the loop pauses on
        it instead of charging the issue (DEL-R49, issue #5847).
        """
        self.hub_check = hub_check
        self.refusal = DeliveryRefusal(
            error=error,
            why=why,
            next=next,
            external_id=external_id,
        )
        super().__init__(error)


#: The reason code of a delivery stopped by the machine, never by the engine
#: (issue #3230): a tool its checks need is missing here, so a retry on the
#: same machine would only fail the same way.
ENVIRONMENT_FAULT = "environment_fault"

#: The reason code of a read of GitHub that failed or did not answer in time
#: (BOARD-R39, DEL-R51). The loop pauses under the same code.
GITHUB_UNREACHABLE = "github_unreachable"


class MissingToolError(DeliveryError):
    """A tool the checks need is not on this machine; the message names it and the path searched."""

    def __init__(self, tool: str, searched: str) -> None:
        """Bind the missing tool and the path it was looked for in."""
        super().__init__(
            f"the checks did not start: {tool} is not in the path {searched}", reason=ENVIRONMENT_FAULT
        )
        self.tool = tool
        self.searched = searched


__all__ = [
    "ENVIRONMENT_FAULT",
    "GITHUB_UNREACHABLE",
    "DeliveryError",
    "DeliveryRefusal",
    "DeliveryRefusedError",
    "MissingToolError",
]
