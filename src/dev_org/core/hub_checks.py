"""What the hub must hold before an attempt, decided once (DEL-R33, issue #697).

``dev-org doctor`` and the loop read the same verdict from here, so the two
can never disagree on what a delivery needs. The probes themselves (is the
key in its file, is ``gh`` logged in) are the caller's: this module knows only
the contract of a check's result, a name with a state and what was found,
and decides which missing things stop an attempt and how that is worded.
None of the checks calls the model; whether it answers is the loop's look.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.core.delivery import DeliveryRefusedError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

#: The checks DEL-E2 names, in the page's order.
CHECK_NAMES: tuple[str, ...] = (
    "program",
    "folders",
    "git",
    "identity",
    "github",
    "main",
    "clone",
    "engine",
    "model",
    "checks",
    "log",
    "tmux",
    "loop",
    "leftovers",
)

#: The checks a delivery does not need (DEL-R32): their absence is a
#: finding, but never the exit code and never a refusal.
NOT_REQUIRED = frozenset({"log", "tmux", "leftovers"})

#: The checks every attempt needs, in DEL-E2 order.
REQUIRED: tuple[str, ...] = tuple(name for name in CHECK_NAMES if name not in NOT_REQUIRED)

#: The event the loop writes when the hub lacks something (DEL-R33).
REFUSED_EVENT = "delivery.refused"


class CheckResult(Protocol):
    """One check's result, as ``doctor`` draws it in a row."""

    @property
    def name(self) -> str:
        """The check's name, as DEL-E2 names it."""

    @property
    def state(self) -> str:
        """``ok``, ``note`` or ``MISSING``."""

    @property
    def found(self) -> str:
        """What was found."""

    @property
    def fix(self) -> str | None:
        """The way to fix it."""

    @property
    def command(self) -> str | None:
        """The command that fixes it."""


@dataclass(frozen=True)
class Missing:
    """A thing a delivery needs that the hub lacks: what, and how to fix it."""

    name: str
    found: str
    fix: str | None = None
    command: str | None = None

    @property
    def reason(self) -> str:
        """The missing thing in one line, the same words ``doctor`` shows."""
        return f"{self.name}: {self.found}"

    @property
    def remedy(self) -> str:
        """The way to fix it, with its command when there is one."""
        parts = [part for part in (self.fix, self.command) if part]
        return " ".join(parts) or "run dev-org doctor"


def missing_for_delivery(results: Iterable[CheckResult]) -> list[Missing]:
    """The missing results a delivery needs, in the order they came."""
    return [
        Missing(result.name, result.found, result.fix, result.command)
        for result in results
        if result.state == "MISSING" and result.name not in NOT_REQUIRED
    ]


def refusal_payload(missing: Sequence[Missing], external_id: str = "") -> dict[str, object]:
    """The ``delivery.refused`` payload: the first missing thing is the reason."""
    first = missing[0]
    payload: dict[str, object] = {
        "reason": first.reason,
        "detail": first.remedy,
        "missing": [item.name for item in missing],
    }
    if external_id:
        payload["external_id"] = external_id
    return payload


def start_refusal(missing: Sequence[Missing]) -> list[str]:
    """The lines ``dev-org start`` prints when it starts no loop."""
    names = ", ".join(item.name for item in missing)
    lines = [f"the hub lacks what a delivery needs: {names}"]
    for item in missing:
        lines.append(f"  {item.reason}")
        lines.append(f"    fix: {item.remedy}")
    return lines


def guard[Issue](
    deliver: Callable[[Issue], object],
    check: Callable[[], list[Missing]],
    emit: Callable[[str, dict[str, object]], None],
) -> Callable[[Issue], object]:
    """``deliver`` behind the hub checks: a missing thing refuses the attempt.

    Before each attempt ``check`` runs; when it names anything missing, the
    attempt writes ``delivery.refused`` with the first missing thing as its
    reason and raises, so no engine session starts.
    """

    def guarded(issue: Issue) -> object:
        missing = check()
        if not missing:
            return deliver(issue)
        external_id = f"GH-{getattr(issue, 'external_id', '')}".removesuffix("GH-")
        emit(REFUSED_EVENT, refusal_payload(missing, external_id))
        first = missing[0]
        raise DeliveryRefusedError(
            error=f"the hub lacks {first.name}",
            why=first.reason,
            next=first.remedy,
            external_id=external_id,
        )

    return guarded
