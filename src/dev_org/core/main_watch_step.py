"""Run the main watch once per look of the running loop (t-GH-1310).

``dev_org.core.main_watch`` decides what to do about a red main; this step is
the part the loop calls. Each look it reads main's recent runs and merges
through a gateway the caller chooses (ADR-DEV-012), acts on the decision,
and journals ``main.red`` while main is red. While main is red the loop's
board is narrowed to the watch's own issue, so no other delivery starts on a
broken base; the hold lifts on the first look that finds main green.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Protocol

from dev_org.core import main_watch

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


class MainWatchGateway(Protocol):
    """What the watch needs from the board host, and nothing of how."""

    def main_runs(self) -> Sequence[main_watch.MainRun]:
        """Recent finished runs on main."""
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


class MainWatchStep:
    """One look of the main watch: read, decide, act, and say whether main is red."""

    def __init__(
        self,
        gateway: MainWatchGateway,
        on_event: Callable[[str, dict[str, object]], None],
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        """Hold the gateway, the event sink and the clock."""
        self.gateway = gateway
        self.on_event = on_event
        self.now = now
        self.red = False
        self.watch_issue: str | None = None

    def look(self) -> bool:
        """Run the watch once; True while main is red."""
        runs = list(self.gateway.main_runs())
        merges = list(self.gateway.main_merges())
        self.watch_issue = self.gateway.open_issue_titled(main_watch.TITLE_MARK)
        action = main_watch.decide(
            runs,
            merges,
            self.now(),
            issue_open=self.watch_issue is not None,
            revert_open=self.gateway.revert_pr_open(),
        )
        last_green, red = main_watch.red_stretch(runs)
        was_red, self.red = self.red, bool(red)
        if not red:
            closed = self._close_issue(last_green)
            if was_red or closed:
                self.on_event("main.green", {"held": False, "closed": closed})
            return False
        since = main_watch.merges_since(merges, last_green)
        failing = list(red[-1].failing_tests)
        culprit = main_watch.suspect(since, failing)
        payload: dict[str, object] = {
            "sha": red[-1].sha,
            "failing_tests": failing,
            "suspect": None if culprit is None else culprit.number,
            "held": True,
            "idle": "main is red: no new delivery starts but the watch's own issue",
        }
        if isinstance(action, main_watch.FileIssue):
            self.watch_issue = self.gateway.file_main_issue(
                title=action.title, body=action.body, labels=action.labels
            )
            payload["filed"] = self.watch_issue
        elif isinstance(action, main_watch.RevertMerge):
            payload["revert"] = self.gateway.open_revert_pr(merge=action.merge, reason=action.reason)
        payload["issue"] = self.watch_issue
        self.on_event("main.red", payload)
        return True

    def _close_issue(self, last_green: main_watch.MainRun | None) -> str | None:
        """Close the watch's open issue once a green run proves main green (t-GH-1324)."""
        number = self.watch_issue
        if number is None or last_green is None:
            return None
        self.gateway.close_main_issue(number, comment=main_watch.green_note(last_green))
        self.watch_issue = None
        return number

    def guard[T](self, fetch: Callable[[], list[T]]) -> Callable[[], list[T]]:
        """Wrap the loop's board read: while main is red, only the watch's issue is offered."""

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
            return [i for i in issues if getattr(i, "external_id", None) == self.watch_issue]

        return guarded
