"""Judge only the pull requests that changed since the last merge pass (issue #6683).

Judging one pull request means reading its reviews, its changed files and its
risk from GitHub, about 25 to 40 seconds each. On 01.01 every pass judged all
10 to 16 open pull requests again, so one pass took up to 18 minutes.

GitHub moves a pull request's ``updated_at`` on every push, review, label and
edit, so a pull request with the same head commit and the same ``updated_at``
has nothing new to judge: its last verdict is reused. The pass then looks at
the new or changed pull requests first, so one that has just turned green is
armed before the unchanged ones.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    #: One pull request as GitHub lists it, or as a pass shaped it.
    Snapshot = Mapping[str, object]

#: The facts whose change since the last pass makes a pull request fresh: green, red or in conflict.
_STATE_FACTS = ("conflict", "checks", "unfinished_checks", "checks_unread")


def _key(snapshot: Snapshot) -> tuple[str, str]:
    """What must change for a pull request to be judged again: its head commit and its last update."""
    return str(snapshot.get("head_sha") or ""), str(snapshot.get("updated_at") or "")


def _state(snapshot: Snapshot) -> tuple[str, ...]:
    """The pull request's key with its merge state, as the last pass saw it."""
    return (*_key(snapshot), *(repr(snapshot.get(name)) for name in _STATE_FACTS))


class VerdictMemory:
    """The last verdict on each open pull request, kept for as long as the loop runs."""

    def __init__(self) -> None:
        """Start with no verdict remembered, so the first pass judges every pull request."""
        self._verdicts: dict[str, tuple[tuple[str, str], dict[str, object]]] = {}
        self._states: dict[str, tuple[str, ...]] = {}
        self.judged: list[str] = []  # the pull requests the last pass judged anew

    def judge(
        self, listed: Sequence[Snapshot], judge_one: Callable[[Snapshot], dict[str, object]]
    ) -> list[dict[str, object]]:
        """Each listed pull request with its verdict; ``judge_one`` runs only on a new or changed one."""
        self.judged = []
        judged = [self._verdict(raw, judge_one) for raw in listed]
        open_now = {str(raw.get("number") or "") for raw in listed}
        self._verdicts = {number: kept for number, kept in self._verdicts.items() if number in open_now}
        return judged

    def _verdict(
        self, raw: Snapshot, judge_one: Callable[[Snapshot], dict[str, object]]
    ) -> dict[str, object]:
        """The remembered verdict when nothing changed since it was made, else a fresh one."""
        number, key = str(raw.get("number") or ""), _key(raw)
        kept = self._verdicts.get(number)
        if kept is not None and kept[0] == key and all(key):
            return {**kept[1], **raw}
        self.judged.append(number)
        verdict = judge_one(raw)
        self._verdicts[number] = (key, verdict)
        return verdict

    def fresh_first[S: Mapping[str, object]](self, snapshots: Sequence[S]) -> list[S]:
        """The pull requests whose head, reviews or merge state changed since the last pass, then the rest.

        The order within each group stays as given.
        """
        last, self._states = self._states, {str(s.get("number") or ""): _state(s) for s in snapshots}
        fresh = [s for s in snapshots if last.get(str(s.get("number") or "")) != _state(s)]
        return fresh + [s for s in snapshots if last.get(str(s.get("number") or "")) == _state(s)]
