"""The engine-independent agent adapter contract (specification 4.1).

The core knows this contract and not the engine's internal protocol. A real
engine is reached through an adapter that implements these operations; the
OpenCode adapters (issue #8) and later engines are separate classes behind
this protocol.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.state.models import Attempt, Checkpoint, Event, Task

#: The mark every engine process this program starts carries in its
#: environment: the id of the process that started it (t-GH-879). Part of the
#: adapter contract, so the core can tell an engine-started process from one a
#: person started by hand — it may end the first, never the second. A process
#: that carries the mark whose starter is gone is a leftover a past session
#: left running; the delivery's own check and the doctor name and end it.
OWNER_ENV = "DEVORG_OWNER_PID"

#: The mark that says "this process is attempt N of issue M" (issue #1252):
#: ``<issue>.<attempt>``. Every engine session dev-org starts carries it, so a
#: ``dev-org`` command the engine runs can tell itself apart from the
#: operator's and refuse to decide for the operator (DEL-R23).
ATTEMPT_ENV = "DEVORG_ATTEMPT"

#: Where every engine leaves the delivery's report, inside its workspace. It is
#: here so that naming the path loads no engine's own library.
REPORT_PATH: Final = PurePosixPath(".devorg") / "report.json"


def attempt_mark(attempt_id: str | None) -> dict[str, str]:
    """The attempt mark for an engine's environment, or nothing without an attempt.

    An attempt id reads ``a-<task id>-<run part>`` (``new_attempt_id``): the
    issue is the task id's trailing number and the attempt is the run part. An
    id of another shape is carried whole, so the mark is never left out.
    """
    if not attempt_id:
        return {}
    head, _, run = attempt_id.rpartition("-")
    issue = re.search(r"(\d+)$", head)
    if issue is None or not run:
        return {ATTEMPT_ENV: attempt_id}
    return {ATTEMPT_ENV: f"{issue.group(1)}.{run}"}


@dataclass(frozen=True)
class SessionUsage:
    """What one engine session used, reported to the core for journaling (LOG-R24/R34).

    ``tokens_in``, ``tokens_out`` and ``request_id`` are the provider's own
    figures (the engine's report, claimed); ``latency_ms`` is what dev-org's
    own clock measured over the call (checked). A part the session did not
    report stays ``None`` (unknown, never 0), the rule the log page already
    follows for ``used``. The core journals the ``session.usage`` record from
    this contract, so it never needs to know how a specific engine reports
    usage (ADR-DEV-012).
    """

    tokens_in: int | None = None
    tokens_out: int | None = None
    latency_ms: int | None = None
    request_id: str | None = None
    #: Model calls retried before they worked in this session (LOG-R25), ``None`` when unknown.
    retries: int | None = None
    #: The model the session itself says it ran on, ``None`` when it named none (issue #1445).
    model: str | None = None


class Capabilities:
    """What an engine supports, per section 4.1.

    Each capability is one of ``supported``, ``emulated``, or
    ``unavailable``. A missing capability must lead to another qualified
    choice or a concrete blockage; it must not be assumed or hidden.
    """

    def __init__(self, *, version: str, **capabilities: str) -> None:
        """Record the engine version and its per-capability state."""
        self.version = version
        self.capabilities = capabilities

    def __getattr__(self, name: str) -> str:
        """Read a capability by its name, defaulting to unavailable."""
        return self.capabilities.get(name, "unavailable")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        """A short, stable representation for logs."""
        return f"Capabilities(version={self.version})"


class EngineError(RuntimeError):
    """An engine adapter could not complete its work.

    The adapter raises this when its engine produced nothing or failed in
    a way the delivery must treat as a blockage. It lives in the adapter
    contract so a core module can catch it without depending on any one
    engine's adapter.
    """


class ModelUnknownError(EngineError):
    """The engine's provider does not know the model the caller chose.

    A delivery names one model, from the project settings or ``--model``
    (DEL-R41). When the provider refuses that model, the delivery ends with
    this cause; it never retries with the engine's own default, because a
    silent fallback hides which model spent the money and which one failed.
    It lives in the adapter contract so the core can report the cause
    without depending on any one engine's adapter.
    """


class DeliveryPartialError(RuntimeError):
    """The engine produced a commit but did not finish the delivery.

    This is a *flow-control* signal, not a blockage: unlike ``EngineError``
    (which aborts the delivery), a partial delivery still opens a PR. The
    runner turns it into a draft PR with the ``partial`` label, without a
    ``Closes`` reference, and asks to split the issue when the reason is a
    budget expiry. The produced commit is carried so the partial work is
    never lost even though the delivery is incomplete.

    The exception carries the commit sha and a short human reason; it lives
    in the adapter contract so the core can catch it without depending on
    any one engine's adapter (issue #251).
    """

    def __init__(self, commit: str, reason: str = "") -> None:
        """Record the produced commit and why the delivery is partial."""
        super().__init__(reason)
        self.commit = commit
        self.reason = reason


@runtime_checkable
class AgentAdapter(Protocol):
    """The common agent adapter contract (section 4.1)."""

    def report_capabilities(self) -> Capabilities:
        """Report what the engine supports, emulates, or lacks."""
        ...

    def start_work(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> None:
        """Start one attempt; a repeated start must not create a second owner."""
        ...

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Deliver a message tied to the task, distinct from a result."""
        ...

    def follow_run(self, attempt: Attempt) -> list[Event]:
        """Yield normalized events for status, progress, and blockage."""
        ...

    def interrupt_and_end(self, attempt: Attempt) -> None:
        """Confirm actual stop, what is secured, and what still runs."""
        ...

    def continue_or_hand_over(self, attempt: Attempt, checkpoint: Checkpoint) -> None:
        """Resume the session, or continue from the organization's checkpoint."""
        ...

    def deliver_result(self, attempt: Attempt) -> None:
        """Return artifacts, evidence, unresolved items, and next action."""
        ...


@dataclass(frozen=True)
class FunctionFacts:
    """One function as a language adapter reads it (ADR-DEV-040); None is not measured."""

    name: str
    lines: int
    body_lines: int | None
    complexity: int | None
    arguments: int | None
    flag_arguments: int | None


@dataclass(frozen=True)
class ClassFacts:
    """One class: its name and whether it is abstract (None when the adapter cannot tell)."""

    name: str
    abstract: bool | None


@dataclass(frozen=True)
class Unit:
    """One function or method for the job count (issue #1697): its name, lines, and the names it shares.

    ``shares`` holds the fields, module variables and functions it uses, and
    its own name, so two units that share one name belong together.
    """

    name: str
    lines: int
    shares: frozenset[str]


@dataclass(frozen=True)
class FileFacts:
    """The neutral facts of one source file; ``functions`` or ``imports`` None is not measured.

    ``path`` is relative to the measured root. Each import is the dotted name
    inside the root, its root package left off (``core.board.Board``).
    """

    path: str
    lines: int
    functions: tuple[FunctionFacts, ...] | None
    classes: tuple[ClassFacts, ...] | None
    imports: tuple[str, ...] | None
    #: Complexity rules switched off by hand in the file (issue #2085); None when not counted.
    noqa: int | None = None
    #: The line of each entry of ``imports``, in the same order (issue #2509); None when not known.
    import_lines: tuple[int, ...] | None = None
    #: The dotted names imported only for type checking, which ``imports`` leaves out (issue #3095);
    #: None when not known.
    type_imports: tuple[str, ...] | None = None


@runtime_checkable
class LanguageAdapter(Protocol):
    """What the quality measure needs from one language (ADR-DEV-040, issue #1686)."""

    name: str

    def files(self, root: Path) -> list[Path]:
        """Every source file under ``root`` the adapter reads, tests left out."""
        ...

    def read(self, root: Path, path: Path) -> FileFacts:
        """The facts of one file under ``root``."""
        ...


__all__ = [
    "ATTEMPT_ENV",
    "OWNER_ENV",
    "REPORT_PATH",
    "AgentAdapter",
    "Capabilities",
    "ClassFacts",
    "EngineError",
    "FileFacts",
    "FunctionFacts",
    "LanguageAdapter",
    "ModelUnknownError",
    "SessionUsage",
    "Unit",
    "attempt_mark",
]
