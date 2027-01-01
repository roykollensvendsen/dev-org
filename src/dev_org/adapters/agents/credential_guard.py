"""Tell the engine a credential refusal, and end a delivery only on a repeat (t-GH-1144).

On 16 December a delivery for issue #697 ended twice with "the engine could
not deliver: refused: a delivery must not read a credential file". The engine
read no credential: it edited a source file with a shell script whose text
held an error message naming the GitHub App key file. The guard was right to
refuse that command, but the refusal ended the whole delivery.

:class:`RefusalCounter` keeps the guard's rules as they are and changes only
what a refusal does. The first refused call is denied to the engine as a tool
refusal with its reason, the session goes on, and the refusal is written to
the trace. A second refusal in the same delivery interrupts the turn and ends
the delivery, because an engine that keeps reaching for a credential is not
doing the work it was given.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny

from dev_org.foundation.state.trace_file import append_record
from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable

#: How many credential refusals one delivery may meet before it ends.
REFUSAL_LIMIT: Final = 2

#: The reason the engine reads with its first refusal, so it can do the work another way.
REFUSAL_REASON: Final = (
    "refused by dev-org: this command names a credential file, and a delivery must "
    "not read one. If you meant to change a file, use your file-editing tool instead "
    "of a shell script that embeds the file's contents. Do not retry this command in "
    "another form: a second refusal ends the delivery."
)

#: The error a delivery ends with once the engine was refused again.
_ENDED: Final = "refused: a delivery must not read a credential file ("


class RefusalCounter:
    """The credential refusals of one delivery, told to the engine and to the trace."""

    def __init__(
        self,
        reads_credential: Callable[[str, dict[str, object]], bool],
        *,
        trace_path: pathlib.Path | None = None,
        task_id: str = "",
        attempt_id: str = "",
    ) -> None:
        """Bind the guard's own rule, the trace file, and the delivery it counts for."""
        self.reads_credential = reads_credential
        self.trace_path = trace_path
        self.task_id = task_id
        self.attempt_id = attempt_id
        self.refusals: list[str] = []

    @property
    def ended(self) -> bool:
        """Whether the delivery met the refusal limit, so no further turn may run."""
        return len(self.refusals) >= REFUSAL_LIMIT

    def decide(
        self, tool_name: str, tool_input: dict[str, object]
    ) -> PermissionResultAllow | PermissionResultDeny:
        """Allow the call, or deny it with the reason; the second denial interrupts."""
        if not self.reads_credential(tool_name, tool_input):
            return PermissionResultAllow()
        what = f"{tool_name}: {_short(tool_input)}"
        self.refusals.append(what)
        self._trace(what, ends=self.ended)
        return PermissionResultDeny(message=REFUSAL_REASON, interrupt=self.ended)

    def end_if_repeated(self, denials: Iterable[str]) -> None:
        """End the delivery once it met the refusal limit, by count or by transcript.

        ``denials`` are the credential denials the session itself reported; the
        larger of that count and this counter's own decides, so a refusal the
        transcript records is never lost.
        """
        reported = list(denials)
        seen = self.refusals if len(self.refusals) >= len(reported) else reported
        if len(seen) >= REFUSAL_LIMIT:
            raise EngineError(_ENDED + seen[-1] + ")")

    def _trace(self, what: str, *, ends: bool) -> None:
        """Append the refusal to the trace as one line; a write failure is ignored."""
        if self.trace_path is None:
            return
        record: dict[str, object] = {
            "event_type": "task.progress",
            "task_id": self.task_id,
            "attempt_id": self.attempt_id,
            "source": "claude-code",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {
                "guard_refusal": what,
                "refusal_count": len(self.refusals),
                "delivery_ends": ends,
                "agent_reported": False,
            },
        }
        try:
            append_record(self.trace_path, record)
        except OSError:
            return


def _short(tool_input: dict[str, object], max_chars: int = 200) -> str:
    """The refused call's input, cut to a size a trace line can carry."""
    text = json.dumps(tool_input, default=str)
    return text if len(text) <= max_chars else text[:max_chars] + "..."


__all__ = ["REFUSAL_LIMIT", "REFUSAL_REASON", "RefusalCounter"]
