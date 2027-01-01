"""Notice a test that fails every delivery's local checks (issue #1893).

On 19 December every delivery for half an hour ended as a draft on the same
test, which none of them touched: a timing test slowed by a merge on main.
CI on main stayed green, so the red-main watch saw nothing. This module is
the policy that catches that shape: when three deliveries of different
issues in a row end as drafts failing the same test, and none of them
changed that test's file or the module it names, it journals
``checks.shared_failure`` with the test and the newest commit on main that
changed its subject, and files one priority-1 issue, as the red-main watch
does. While that issue is open no second one is filed.

Only the policy lives here. Finding the commit and filing the issue go
through callables and a gateway the caller chooses (ADR-DEV-012).
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.main_watch.main_watch import ISSUE_LABELS, files_point_to
from dev_org.model.results.junit_results import named_tests

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: This many deliveries in a row failing one untouched test make it shared.
LIMIT = 3

#: The event the loop writes for a shared failure.
EVENT = "checks.shared_failure"

#: The marker in the issue title, so the loop finds its own open issue.
TITLE_MARK = "A test fails every delivery"


class SharedFailureBoard(Protocol):
    """What the policy needs from the board host, and nothing of how."""

    def open_issue_titled(self, mark: str) -> str | None:
        """The open issue whose title starts with a mark."""
        ...

    def file_main_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        """File a priority-1 issue; return its number."""
        ...


@dataclasses.dataclass(frozen=True)
class Ending:
    """One delivery's end as the loop's ``delivery.ended`` event tells it."""

    issue: str
    failing_tests: tuple[str, ...]
    changed_files: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class SharedFailure:
    """One test failing ``count`` unrelated deliveries, and what was done."""

    test: str
    issues: tuple[str, ...]
    commit: str
    issue: str | None = None


def ending_from_event(event_type: str, payload: Mapping[str, object]) -> Ending | None:
    """The delivery ending an event tells of, or None for any other event.

    A delivery that stopped before it opened a pull request never ran its
    checks, so it neither counts nor breaks a streak.
    """
    if event_type != "delivery.ended" or payload.get("pr") is None:
        return None
    failing = payload.get("failing_tests") if payload.get("draft") else None
    changed = payload.get("changed_files")
    return Ending(
        issue=str(payload.get("issue", "")),
        failing_tests=named_tests(failing),
        changed_files=tuple(map(str, changed)) if isinstance(changed, list) else (),
    )


def touches(ending: Ending, test: str) -> bool:
    """Whether a delivery changed the test's file or the module the file names."""
    return files_point_to(ending.changed_files, [test])


def issue_title(test: str) -> str:
    """The title of the issue for one test."""
    return f"{TITLE_MARK}: {test}"


def issue_body(shared: SharedFailure) -> str:
    """A ready slice for the shared failure, in the loop's grammar."""
    issues = ", ".join(shared.issues)
    return "\n".join(
        [
            "## Why",
            "",
            (
                f"The deliveries of {issues} each ended as a draft failing `{shared.test}` "
                "in their local checks, and none of them changed that test or the module "
                f"it names. The newest commit on main that changed it is {shared.commit or '(not found)'}."
            ),
            "",
            "## Acceptance criteria",
            "",
            f"- [ ] 1. `{shared.test}` passes in the local checks of a delivery that does not touch it.",
            "- [ ] 2. A regression test on main keeps it from coming back.",
            "",
            "## Expected files",
            "",
            "- src/dev_org/",
            "",
            "## Depends on",
            "",
            "- nothing",
        ]
    )


class SharedFailureWatch:
    """Count deliveries in a row failing one untouched test; file one issue at the limit."""

    def __init__(
        self,
        board: Callable[[], SharedFailureBoard],
        last_commit: Callable[[str], str],
        on_event: Callable[[str, dict[str, object]], None],
        limit: int = LIMIT,
    ) -> None:
        """Hold the board factory, the commit lookup, the event sink and the limit."""
        self.board = board
        self.last_commit = last_commit
        self.on_event = on_event
        self.limit = limit
        self._streaks: dict[str, list[str]] = {}

    def record(self, ending: Ending) -> list[SharedFailure]:
        """Count one delivery's end; the shared failures it completes."""
        untouched = {test for test in ending.failing_tests if not touches(ending, test)}
        for test in list(self._streaks):
            if test not in untouched:
                del self._streaks[test]
        found: list[SharedFailure] = []
        for test in sorted(untouched):
            streak = self._streaks.setdefault(test, [])
            if ending.issue not in streak:
                streak.append(ending.issue)
            if len(streak) == self.limit:
                found.append(self._report(test, tuple(streak)))
        return found

    def _report(self, test: str, issues: tuple[str, ...]) -> SharedFailure:
        shared = SharedFailure(test=test, issues=issues, commit=self.last_commit(test))
        self.on_event(EVENT, {"test": test, "issues": list(issues), "commit": shared.commit})
        shared = dataclasses.replace(shared, issue=self._file(shared))
        self.on_event("checks.shared_failure_issue", {"test": test, "issue": shared.issue})
        return shared

    def _file(self, shared: SharedFailure) -> str:
        board = self.board()
        title = issue_title(shared.test)
        open_issue = board.open_issue_titled(title)
        if open_issue is not None:
            return open_issue
        return board.file_main_issue(title=title, body=issue_body(shared), labels=ISSUE_LABELS)

    def sink(
        self, on_event: Callable[[str, dict[str, object]], None]
    ) -> Callable[[str, dict[str, object]], None]:
        """The loop's event sink, counting each delivery's end it passes on."""

        def emit(event_type: str, payload: dict[str, object]) -> None:
            on_event(event_type, payload)
            ending = ending_from_event(event_type, payload)
            if ending is not None:
                self.record(ending)

        return emit

    def replay(self, records: Iterable[Mapping[str, object]]) -> list[SharedFailure]:
        """Feed trace records through the watch; the shared failures, in order."""
        found: list[SharedFailure] = []
        for record in records:
            raw = record.get("payload")
            payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
            ending = ending_from_event(str(record.get("event_type", "")), payload)
            if ending is not None:
                found.extend(self.record(ending))
        return found
