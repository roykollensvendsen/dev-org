"""File an issue when one test fails every delivery's local checks (t-GH-1893).

On 19 December every delivery for half an hour ended as a draft: each failed
its local checks on the same timing test, which none of them touched. CI on
main stayed green, so the red-main watch saw nothing. This watch closes that
gap from the loop's side: when :data:`SHARED_AFTER` different deliveries in a
row fail their local checks on the same test, and none of their changes touch
that test or the module it names, it writes ``checks.shared_failure`` naming
the test and the newest merge on main that changed its subject, and files one
priority-1 issue for the test, exactly as the red-main watch files one for a
red main. While that issue is open, no second one is filed.

The watch knows only the contract of the board host (ADR-DEV-012): the
caller hands it the same gateway the red-main watch uses.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Protocol

from dev_org.core import main_watch

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: How many different deliveries in a row must fail on one test.
SHARED_AFTER = 3

#: The marker in the issue title, so the watch finds its own open issue.
TITLE_MARK = "Checks fail every delivery"


class SharedFailureGateway(Protocol):
    """What the watch needs from the board host, and nothing of how."""

    def main_merges(self) -> Sequence[main_watch.Merge]:
        """Recent merges into main, with the files each changed."""
        ...

    def open_issue_titled(self, mark: str) -> str | None:
        """The open issue whose title starts with a mark."""
        ...

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File an issue; return its number."""
        ...


def touches(changed: Sequence[str], test: str) -> bool:
    """Whether a delivery's changed files touch the test's file or the module it names."""
    never = dt.datetime.min.replace(tzinfo=dt.UTC)
    probe = main_watch.Merge(number=0, sha="", merged=never, title="", files=tuple(changed))
    return main_watch.points_to(probe, [test])


def last_change(merges: Sequence[main_watch.Merge], test: str) -> main_watch.Merge | None:
    """The newest merge that changed the test's file or the module it names."""
    pointed = [merge for merge in merges if main_watch.points_to(merge, [test])]
    return max(pointed, key=lambda merge: merge.merged) if pointed else None


def issue_body(test: str, culprit: main_watch.Merge | None, deliveries: Sequence[str]) -> str:
    """The ready priority-1 slice for the test, in the loop's slice grammar."""
    blame = (
        f"PR #{culprit.number} ({culprit.sha[:12]}): {culprit.title}"
        if culprit is not None
        else "no recent merge on main changed it"
    )
    test_file = test.split("::", 1)[0]
    lines = [
        "## Why",
        "",
        f"{len(deliveries)} deliveries in a row failed their local checks on `{test}`,",
        "which none of their changes touch, so each ended as a draft.",
        f"The last change on main to its subject: {blame}.",
        "",
        "## Deliveries",
        "",
        *[f"- {issue}" for issue in deliveries],
        "",
        "## Acceptance criteria",
        "",
        f"- [ ] 1. `{test}` passes in the local checks on main again.",
        "",
        "## Expected files",
        "",
        f"- {test_file}",
        "",
        "## Depends on",
        "",
        "- nothing",
    ]
    return "\n".join(lines)


class SharedFailureWatch:
    """Count unrelated local-check failures per test; file one issue at the third."""

    def __init__(
        self,
        gateway: SharedFailureGateway,
        on_event: Callable[[str, dict[str, object]], None],
        after: int = SHARED_AFTER,
    ) -> None:
        """Hold the gateway, the event sink and the threshold."""
        self.gateway = gateway
        self.on_event = on_event
        self.after = after
        self.test: str | None = None
        self.deliveries: list[str] = []

    def reset(self) -> None:
        """A delivery that did not fail on an untouched test breaks the run."""
        self.test = None
        self.deliveries = []

    def record(self, issue: str, test: str | None, changed: Sequence[str] = ()) -> None:
        """Account one delivery: its issue, the test it failed on, its changed files."""
        if test is None or touches(changed, test):
            self.reset()
            return
        if test != self.test:
            self.test, self.deliveries = test, []
        if issue in self.deliveries:
            return
        self.deliveries.append(issue)
        if len(self.deliveries) >= self.after:
            self._report(test)

    def _report(self, test: str) -> None:
        culprit = last_change(list(self.gateway.main_merges()), test)
        payload: dict[str, object] = {
            "test": test,
            "commit": None if culprit is None else culprit.sha,
            "pr": None if culprit is None else culprit.number,
            "deliveries": list(self.deliveries),
        }
        title = f"{TITLE_MARK}: {test}"
        open_issue = self.gateway.open_issue_titled(title)
        if open_issue is None:
            payload["filed"] = self.gateway.file_main_issue(
                title=title,
                body=issue_body(test, culprit, self.deliveries),
                labels=main_watch.ISSUE_LABELS,
            )
        else:
            payload["issue"] = open_issue
        self.on_event("checks.shared_failure", payload)


def note(watch: SharedFailureWatch | None, issue: str, error: Exception | None, reason: str | None) -> None:
    """Hand one delivery's outcome to the watch, if the caller gave the loop one.

    A success (``error`` is None) or a failure other than the local checks
    naming a test breaks the run. The test is read off the exception's
    ``failed_test`` attribute and the delivery's changes off ``changed_files``.
    """
    if watch is None:
        return
    test = getattr(error, "failed_test", None) if reason == "local_checks_failed" else None
    if not isinstance(test, str) or not test:
        watch.reset()
        return
    watch.record(issue, test, tuple(getattr(error, "changed_files", ()) or ()))
