"""Run the main watch once per look of the running loop (t-GH-1310).

``dev_org.core.merge.main_watch.main_watch`` decides what to do about a red main; this step is
the part the loop calls. Each look it reads main's recent runs and merges
through a gateway the caller chooses (ADR-DEV-012), acts on the decision,
and journals ``main.red`` while main is red. While main is red the loop's
board is narrowed to the watch's own issue, so no other delivery starts on a
broken base; the hold lifts on the first look that finds a passing run after
the red one, never on a read that shows no verdict at all (issue #3344).
Given the lanes' room, a main red from a known test holds nothing until one of
its bounds is reached, and ``main.red`` names that bound (issue #4492).
A new watch takes its red state from the journal, so the first green look after
a restart still writes ``main.green`` (issue #6159).
Just before it files, the watch asks again for an open issue of the same title,
so two loops that see one red main file one issue (issue #6706).
The older "Mend red main: <test>" title counts as the watch's own: it stops a
second issue for its test, and a green run closes it (issue #6759).
A green draft on the watch's issue is readied and armed while main is red (issue #6806).
A red run whose failing tests pass in a later finished run is left out, and
``main.red`` names it under ``ignored`` (issue #6955). While main's last
finished run is over half an hour old, each look journals ``main.checks_stale``.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.main_watch import (
    checks_age,
    main_watch,
    old_red_titles,
    red_fix_ready,
    red_main_repeat,
    superseded_red,
)
from dev_org.core.merge.main_watch.main_failures import FailureReader
from dev_org.core.merge.main_watch.red_main_bound import UNKNOWN
from dev_org.model.board.board import BoardIssue, slice_reasons

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from pathlib import Path

    from dev_org.core.merge.main_watch.main_mend import MainMend
    from dev_org.core.merge.main_watch.old_red_titles import OpenTitled
    from dev_org.core.merge.main_watch.red_fix_ready import RedFixGateway
    from dev_org.core.merge.main_watch.red_main_bound import LaneRoom
    from dev_org.core.merge.main_watch.red_main_repeat import RepeatIssues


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

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...

    def open_revert_pr(self, *, merge: main_watch.Merge, reason: str) -> str:
        """Open a revert pull request; return its number."""
        ...

    def close_main_issue(self, number: str, *, comment: str) -> None:
        """Comment on the watch's issue and close it."""
        ...

    def close_revert_prs(self, *, comment: str) -> list[str]:
        """Comment on every open watch revert and close it; return their numbers."""
        ...


#: How much of the journal's tail is read for main's last turn; a red main is journalled every look.
JOURNAL_TAIL_BYTES = 4_000_000

_TURNS = frozenset({"main.red", "main.green"})


def _turn(line: str) -> str | None:
    """The line's ``main.red`` or ``main.green``, or None for any other line."""
    if '"main.' not in line:
        return None
    try:
        record = json.loads(line)
    except ValueError:
        return None
    kind = record.get("event_type") if isinstance(record, dict) else None
    return kind if kind in _TURNS else None


def red_in_journal(lines: Iterable[str]) -> bool:
    """Whether the newest of ``main.red`` and ``main.green`` in the journal's lines is ``main.red``."""
    newest = None
    for line in lines:
        newest = _turn(line) or newest
    return newest == "main.red"


def journalled_red(journal: Path) -> bool:
    """Whether the journal's tail last says main is red; False when it cannot be read (issue #6159)."""
    try:
        with journal.open("rb") as handle:
            handle.seek(max(0, journal.stat().st_size - JOURNAL_TAIL_BYTES))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return False
    return red_in_journal(text.splitlines())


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


class MainWatchStep:
    """One look of the main watch: read, decide, act, and say whether main is red."""

    def __init__(
        self,
        gateway: MainWatchGateway,
        on_event: Callable[[str, dict[str, object]], None],
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        mend: MainMend | None = None,
        *,
        room: LaneRoom | None = None,
    ) -> None:
        """Hold the gateway, the event sink, the clock, the mend (issue #4176) and the lanes' room.

        Without ``room`` a red main holds all new work; with it the lanes keep
        working within its bounds while main is red from a known test (issue #4492).
        """
        self.gateway = gateway
        self.mend = mend
        self.room = room
        #: Set by the caller, so a red from a recently closed issue's test reopens it as flaky (issue #5827).
        self.repeat: RepeatIssues | None = None
        #: Set by the caller, so a green main also closes the older "Mend red main" issues (issue #6759).
        self.old_titles: OpenTitled | None = None
        #: Set by the caller, so a green draft on the watch's issue turns ready and is armed (issue #6806).
        self.fixes: RedFixGateway | None = None
        #: The bound holding new work this look; None while the lanes keep working.
        self.bound: str | None = UNKNOWN
        self.on_event = on_event
        self.now = now
        self._failures = FailureReader(gateway.main_run_logs)
        #: Whether main was red at the last look; the caller seeds it from the journal (issue #6159).
        self.red = False
        self.watch_issue: str | None = None
        #: Whether this look filed the issue; the board read predates it (t-GH-1806).
        self.just_filed = False
        #: The red runs this look left out, their failing tests passing later (issue #6955).
        self.left_out: list[superseded_red.Superseded] = []

    def _runs(self) -> list[main_watch.MainRun]:
        """Main's recent runs, each red one naming its failing tests (issues #3348, #6955).

        A red run whose failing tests pass in a later finished run is left out,
        and kept in ``left_out`` for the look's record (issue #6955).
        """
        runs = list(self.gateway.main_runs())
        red = set(main_watch.red_stretch(runs)[1])
        runs = [self._failures.name(run) if run in red else run for run in runs]
        self.left_out = superseded_red.superseded(main_watch.red_stretch(runs)[1])
        gone = {item.run for item in self.left_out}
        return [run for run in runs if run not in gone]

    def look(self) -> bool:
        """Run the watch once; True while main is red."""
        runs = self._runs()
        stale = checks_age.stale_record(runs, self.now())
        if stale is not None:  # main has had no finished run for a while (issue #6955)
            self.on_event(checks_age.CHECKS_STALE, stale)
        self.just_filed = False
        self.watch_issue = self.gateway.open_issue_titled(main_watch.TITLE_MARK)
        last_green, red = main_watch.red_stretch(runs)
        if self._unproven(last_green, red):
            return self._still_held()
        was_red, self.red = self.red, bool(red)
        if not red:
            return self._green(last_green, runs, was_red=was_red)
        # Only a red main needs the merges, a read of half a minute a look waits for (issue #2542).
        merges = list(self.gateway.main_merges())
        action = main_watch.decide(
            runs,
            merges,
            self.now(),
            issue_open=self.watch_issue is not None,
            revert_open=self.gateway.revert_pr_open(),
        )
        since = main_watch.merges_since(merges, last_green, red[-1])
        failing = list(red[-1].failing_tests)
        culprit = main_watch.to_revert(since, failing, main_watch.run_messages(red[-1]))
        payload: dict[str, object] = {
            "sha": red[-1].sha,
            "failing_tests": failing,
            "suspect": None if culprit is None else culprit.number,
            **self._held(red),
        }
        if self.left_out:
            payload["ignored"] = superseded_red.record(self.left_out)
        if isinstance(action, main_watch.FileIssue):
            self._file_or_reopen(action, red[-1], payload, merges)
        elif isinstance(action, main_watch.RevertMerge):
            payload["revert"] = self.gateway.open_revert_pr(merge=action.merge, reason=action.reason)
        payload["issue"] = self.watch_issue
        self._ready_fix(payload)
        self.on_event("main.red", payload)
        if self.mend is not None:
            self.mend.look(red, self.on_event, since)
        return True

    def _ready_fix(self, payload: dict[str, object]) -> None:
        """Ready and arm a green draft on the watch's issue, so a fix never waits on a person (#6806)."""
        if self.fixes is None or self.watch_issue is None:
            return
        readied = red_fix_ready.ready_red_fixes(self.fixes, self.watch_issue, self.on_event)
        if readied:
            payload["readied"] = readied

    def _file_or_reopen(
        self,
        action: main_watch.FileIssue,
        newest: main_watch.MainRun,
        payload: dict[str, object],
        merges: Sequence[main_watch.Merge],
    ) -> None:
        """Comment on the open issue of the same title, reopen a recent one (#5827), or file one."""
        self.just_filed = True
        if self._already_filed(action.title, newest, payload) or self._reopened(newest, payload, merges):
            return
        self.watch_issue = self.gateway.file_main_issue(
            title=action.title, body=action.body, labels=action.labels
        )
        payload["filed"] = self.watch_issue

    def _already_filed(self, title: str, newest: main_watch.MainRun, payload: dict[str, object]) -> bool:
        """Comment on an open issue of the same title instead of filing it again; False when none is open.

        The look began by asking for an open issue, but its reads since then take up to
        a minute, and a second loop may have filed meanwhile (issue #6706). An open
        "Mend red main" issue for the same test counts as the same issue (issue #6759).
        """
        twin = old_red_titles.twin_title(title)
        number = self.gateway.open_issue_titled(title) or (twin and self.gateway.open_issue_titled(twin))
        if not number:
            return False
        self.watch_issue = number
        self.gateway.add_issue_comment(number, main_watch.same_red_note(newest))
        payload["commented"] = number
        return True

    def _reopened(
        self, newest: main_watch.MainRun, payload: dict[str, object], merges: Sequence[main_watch.Merge]
    ) -> bool:
        """Deal with a red that a recently closed issue already names; False when none does.

        The issue is reopened only when the red commit contains the commit that
        closed it; an older red leaves it closed and files nothing (issue #5904).
        """
        if self.repeat is None:
            return False
        match = red_main_repeat.match_for(
            self.repeat, main_watch.TITLE_MARK, newest.failing_tests, now=self.now()
        )
        if match is None:
            return False
        fix = red_main_repeat.closing_merge(match, merges)
        if not red_main_repeat.holds_fix(newest, fix, match, merges):
            self.watch_issue = None
            payload["stale"] = match.number
            self.on_event(
                "main.red_stale",
                {"issue": match.number, "sha": newest.sha, "fix": None if fix is None else fix.sha},
            )
            return True
        self.watch_issue = red_main_repeat.reopen(self.repeat, match, newest.failing_tests, sha=newest.sha)
        payload["reopened"] = self.watch_issue
        return True

    def _held(self, red: Sequence[main_watch.MainRun]) -> dict[str, object]:
        """Whether this red look holds new work, and the bound that holds it (issue #4492)."""
        self.bound = UNKNOWN if self.room is None else self.room.bound(red, self.now())
        if self.bound is None:
            return {"held": False, "bound": None, "idle": "main is red from a known test: lanes keep working"}
        return {
            "held": True,
            "bound": self.bound,
            "idle": "main is red: no new delivery starts but the watch's own issue",
        }

    def _green(
        self, last_green: main_watch.MainRun | None, runs: Sequence[main_watch.MainRun], *, was_red: bool
    ) -> bool:
        """Close what a green main makes needless, free the mend, and say main is not red."""
        closed = self._close_issue(last_green, runs)
        reverts = self._close_reverts(last_green)
        old = self._close_old_titles(last_green)
        if was_red or closed or reverts or old:
            extra: dict[str, object] = {"reverts_closed": reverts} if reverts else {}
            if old:
                extra["old_closed"] = old
            self.on_event("main.green", {"held": False, "closed": closed, **extra})
        if self.mend is not None:
            self.mend.green(self.on_event)
        return False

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
        self.bound = UNKNOWN
        self.on_event(
            "main.red",
            {
                "held": True,
                "bound": UNKNOWN,
                "issue": self.watch_issue,
                "idle": "main is red: no run on main has passed since the red one",
            },
        )
        return True

    def _close_issue(
        self, last_green: main_watch.MainRun | None, runs: Sequence[main_watch.MainRun]
    ) -> str | None:
        """Close the watch's open issue once a green run proves main green (t-GH-1324)."""
        number = self.watch_issue
        if number is None or last_green is None:
            return None
        if self.repeat is not None and self._kept_flaky(self.repeat, number, last_green, runs):
            return None  # a flaky test's issue waits for the merge of its fix (issues #5827, #5950)
        self.gateway.close_main_issue(number, comment=main_watch.green_note(last_green))
        self.watch_issue = None
        return number

    def _kept_flaky(
        self,
        repeat: RepeatIssues,
        number: str,
        green: main_watch.MainRun,
        runs: Sequence[main_watch.MainRun],
    ) -> bool:
        """Whether the issue stays open at green: flaky already, or its test unchanged since the red run.

        A green run on commits that never touched the failing test proves nothing
        about a test that fails only sometimes, so the issue is marked flaky (issue #5950).
        """
        body = repeat.main_issue_body(number)
        if red_main_repeat.is_flaky(body):
            return True
        tests = sorted(test for test in red_main_repeat.named_tests(body) if "::" in test)
        red = red_main_repeat.last_red_before(runs, green)
        if not tests or red is None:
            return False
        if red_main_repeat.changed_since(red, green, list(self.gateway.main_merges()), tests):
            return False
        repeat.mark_main_issue_flaky(
            number,
            body=red_main_repeat.green_flaky_body(body, tests, green.sha),
            comment=red_main_repeat.green_flaky_note(tests, green.sha),
        )
        self.on_event("main.green_flaky", {"issue": number, "tests": tests, "sha": green.sha})
        return True

    def _close_old_titles(self, last_green: main_watch.MainRun | None) -> list[str]:
        """Close each open "Mend red main" issue whose test passed in the green run (issue #6759)."""
        if self.old_titles is None or last_green is None:
            return []
        return old_red_titles.close_old(
            self.old_titles,
            last_green,
            lambda number, comment: self.gateway.close_main_issue(number, comment=comment),
        )

    def _close_reverts(self, last_green: main_watch.MainRun | None) -> list[str]:
        """Close the watch's open reverts once a green run proves them needless (issue #3640)."""
        if last_green is None:
            return []
        return list(self.gateway.close_revert_prs(comment=main_watch.revert_closed_note(last_green)))

    def _unpicked(self, held: Sequence[object]) -> None:
        """Say why the watch's issue cannot be picked, and revert at once (t-GH-1806)."""
        if self.watch_issue is None or self.just_filed:
            return
        reasons = unpicked_reasons(held)
        if reasons is None:
            return
        payload: dict[str, object] = {"issue": self.watch_issue, "reasons": reasons}
        last_green, red = main_watch.red_stretch(self._runs())
        culprit = (
            main_watch.to_revert(
                main_watch.merges_since(list(self.gateway.main_merges()), last_green, red[-1]),
                red[-1].failing_tests,
                main_watch.run_messages(red[-1]),
            )
            if red
            else None
        )
        if culprit is not None and not self.gateway.revert_pr_open():
            reason = (
                f"Main is red and its own issue #{self.watch_issue} cannot be picked "
                f"({'; '.join(reasons)}), so PR #{culprit.number} is reverted now."
            )
            payload["revert"] = self.gateway.open_revert_pr(merge=culprit, reason=reason)
        self.on_event("main.red_unpicked", payload)

    def _let_through(self, issue_id: object) -> bool:
        """Whether the red-main hold lets an issue through: the watch's own, or the running mend."""
        return issue_id == self.watch_issue or (self.mend is not None and self.mend.exempt(issue_id))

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
            if not red or self.bound is None:
                return issues
            held = [i for i in issues if self._let_through(getattr(i, "external_id", None))]
            self._unpicked(held)
            return held

        return guarded
