"""Run the main watch once per look of the running loop (t-GH-1310).

``dev_org.core.main_watch`` decides what to do about a red main; this step is
the part the loop calls. Each look it reads main's recent runs and merges
through a gateway the caller chooses (ADR-DEV-012), acts on the decision,
and journals ``main.red`` while main is red. While main is red from
a known failing test the lanes keep taking issues (``core.main_wait``, issue
#3361). With no known test, too many waiting pull requests, or two hours of
red, the loop's board is narrowed to the watch's own issue; the hold lifts on
the first look that finds a passing run after the red one, never on
a read that shows no verdict at all (issue #3344).
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Protocol

from dev_org.core import main_watch
from dev_org.core.board import BoardIssue, slice_reasons
from dev_org.core.main_failures import FailureReader

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.main_wait import KeepWorking


class MainWatchGateway(Protocol):
    """What the watch needs from the board host, and nothing of how."""

    def main_runs(self) -> Sequence[main_watch.MainRun]:
        """Recent finished runs on main."""
        ...

    def main_run_logs(self, run_id: str) -> Sequence[str]:
        """The whole logs of one main run's failed jobs."""
        ...

    def main_merges(self) -> Sequence[main_watch.Merge]:
        """Recent merges into main."""
        ...

    def open_issue_titled(self, mark: str) -> str | None:
        """The open issue whose title starts with a mark."""
        ...

    def revert_pr_open(self) -> bool:
        """Whether a watch revert is open."""
        ...

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File the watch's issue; return its number."""
        ...

    def open_revert_pr(self, *, merge: main_watch.Merge, reason: str) -> str:
        """Open a revert pull request; return its number."""
        ...

    def close_main_issue(self, number: str, *, comment: str) -> None:
        """Comment on the watch's issue and close it."""
        ...


#: Reasons that mean the watch's issue is already being worked, not stuck.
_RUNNING = frozenset({"it already has an open PR", "a branch already exists for it"})


def unpicked_reasons(held: Sequence[object]) -> list[str] | None:
    """Why the watch's issue cannot be picked now, or None when it can or is running."""
    if not held:
        return ["it is not on the open board"]
    issue = held[0]
    if not isinstance(issue, BoardIssue):
        return None
    reasons = slice_reasons(issue, [issue])
    if not reasons or _RUNNING & set(reasons):
        return None
    return reasons


#: Why the loop's board is held when nothing says the lanes may go on.
_HELD = "no new delivery starts but the watch's own issue"


class MainWatchStep:
    """One look of the main watch: read, decide, act, and say whether main is red."""

    def __init__(
        self,
        gateway: MainWatchGateway,
        on_event: Callable[[str, dict[str, object]], None],
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        keep: KeepWorking | None = None,
    ) -> None:
        """Hold the gateway, the event sink, the clock, and what lets the lanes go on under a red main."""
        self.keep = keep
        #: Why only the watch's issue is offered while main is red; None when the lanes go on.
        self.hold: str | None = _HELD
        self.gateway = gateway
        self.on_event = on_event
        self.now = now
        self._failures = FailureReader(gateway.main_run_logs)
        self.red = False
        self.watch_issue: str | None = None
        #: Whether this look filed the issue; the board read predates it (t-GH-1806).
        self.just_filed = False

    def _runs(self) -> list[main_watch.MainRun]:
        """Main's recent runs, the newest red one naming its failing tests (issue #3348)."""
        runs = list(self.gateway.main_runs())
        _, red = main_watch.red_stretch(runs)
        if not red:
            return runs
        newest = red[-1]
        return [self._failures.name(run) if run is newest else run for run in runs]

    def look(self) -> bool:
        """Run the watch once; True while main is red."""
        runs = self._runs()
        self.just_filed = False
        self.watch_issue = self.gateway.open_issue_titled(main_watch.TITLE_MARK)
        last_green, red = main_watch.red_stretch(runs)
        if self._unproven(last_green, red):
            return self._still_held()
        was_red, self.red = self.red, bool(red)
        if not red:
            if self.keep is not None:
                self.keep.wait.note_green()
            closed = self._close_issue(last_green)
            if was_red or closed:
                self.on_event("main.green", {"held": False, "closed": closed})
            return False
        self._weigh(red[0].finished, red[-1].run_id)
        # Only a red main needs the merges, a read of half a minute a look waits for (issue #2542).
        merges = list(self.gateway.main_merges())
        action = main_watch.decide(
            runs,
            merges,
            self.now(),
            issue_open=self.watch_issue is not None,
            revert_open=self.gateway.revert_pr_open(),
        )
        since = main_watch.merges_since(merges, last_green)
        failing = list(red[-1].failing_tests)
        culprit = main_watch.to_revert(since, failing)
        payload: dict[str, object] = {
            "sha": red[-1].sha,
            "failing_tests": failing,
            "suspect": None if culprit is None else culprit.number,
            **self._held(),
        }
        if isinstance(action, main_watch.FileIssue):
            self.watch_issue = self.gateway.file_main_issue(
                title=action.title, body=action.body, labels=action.labels
            )
            payload["filed"] = self.watch_issue
            self.just_filed = True
        elif isinstance(action, main_watch.RevertMerge):
            payload["revert"] = self.gateway.open_revert_pr(merge=action.merge, reason=action.reason)
        payload["issue"] = self.watch_issue
        self.on_event("main.red", payload)
        return True

    def _unproven(self, last_green: main_watch.MainRun | None, red: Sequence[main_watch.MainRun]) -> bool:
        """Whether a held main shows no verdict at all, so nothing proves it green."""
        if red or last_green is not None:
            return False
        return self.red or self.watch_issue is not None

    def _still_held(self) -> bool:
        """Keep the hold when no passing run on main follows the red one (issue #3344).

        A read that shows no verdict at all, only cancelled or unfinished runs,
        proves nothing about main, so it neither lifts the hold nor closes the issue.
        """
        self.red = True
        self._weigh(None, "")
        idle = {"idle": "main is red: no run on main has passed since the red one"} if self.hold else {}
        self.on_event("main.red", {**self._held(), "issue": self.watch_issue, **idle})
        return True

    def _weigh(self, since: dt.datetime | None, run_id: str) -> None:
        """Decide whether the lanes go on while main is red (issue #3361)."""
        if self.keep is not None:
            self.hold = self.keep.red(since=since, run_id=run_id, issue=self.watch_issue)

    def _held(self) -> dict[str, object]:
        """The event's words on whether the board is held, and why."""
        if self.hold is None:
            return {"held": False}
        return {"held": True, "idle": f"main is red: {self.hold}"}

    def _close_issue(self, last_green: main_watch.MainRun | None) -> str | None:
        """Close the watch's open issue once a green run proves main green (t-GH-1324)."""
        number = self.watch_issue
        if number is None or last_green is None:
            return None
        self.gateway.close_main_issue(number, comment=main_watch.green_note(last_green))
        self.watch_issue = None
        return number

    def _unpicked(self, held: Sequence[object]) -> None:
        """Say why the watch's issue cannot be picked, and revert at once (t-GH-1806)."""
        if self.watch_issue is None or self.just_filed:
            return
        reasons = unpicked_reasons(held)
        if reasons is None:
            return
        payload: dict[str, object] = {"issue": self.watch_issue, "reasons": reasons}
        last_green, red = main_watch.red_stretch(self._runs())
        since = main_watch.merges_since(list(self.gateway.main_merges()), last_green)
        culprit = main_watch.to_revert(since, red[-1].failing_tests) if red else None
        if culprit is not None and not self.gateway.revert_pr_open():
            reason = (
                f"Main is red and its own issue #{self.watch_issue} cannot be picked "
                f"({'; '.join(reasons)}), so PR #{culprit.number} is reverted now."
            )
            payload["revert"] = self.gateway.open_revert_pr(merge=culprit, reason=reason)
        self.on_event("main.red_unpicked", payload)

    def guard[T](self, fetch: Callable[[], list[T]]) -> Callable[[], list[T]]:
        """Wrap the loop's board read: under a held red main, only the watch's issue is offered.

        When the lanes go on, the watch's issue comes first and the rest after it.
        """

        def guarded() -> list[T]:
            issues = fetch()
            try:
                red = self.look()
            except (
                OSError,
                ValueError,
                RuntimeError,
                KeyError,
            ) as error:  # a failed read never stops the loop
                self.on_event("main.watch_failed", {"error": str(error)})
                return issues
            if not red:
                return issues
            held = [i for i in issues if getattr(i, "external_id", None) == self.watch_issue]
            self._unpicked(held)
            return held if self.hold else held + [i for i in issues if i not in held]

        return guarded
