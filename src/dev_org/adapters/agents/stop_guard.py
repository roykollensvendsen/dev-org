"""Keep a delivery going until its criteria are proven (issue #1145).

On 16 December most drafts were not out of time: Claude Code ended its own
session after one step and reported the issue as only partly done, with most
of its budget left. The ``Stop`` hook here (the Agent SDK's hook that runs
when the model tries to end its turn) sends the engine on while a criterion
has no evidence in ``.devorg/report.json`` and more than five minutes are left.
A stop that added no commit is sent on once, since an attempt that ends
seconds after it starts has made none yet (issue #1488); a second such stop
may end, so a stuck engine is never held in a loop. While less than half
the engine's time is used, such a stop is sent on up to three times, since
an attempt that found its work already done ended as a draft at 8 of 22
minutes (issue #1639). A turn whose mandate lists no criteria, such as the
rebase hand-back, is sent on once when it stops early with no commit, since
one ended after 111 of 1320 seconds with nothing done (issue #1782).
A criterion counts as proven only when its ``path::test`` names a test that
exists, since one attempt reported tests it never wrote and stopped at 280 of
1320 seconds (issue #2082).
A stop whose report proves every criterion is still sent on, while less than
half the time is used, when the engine's own last words admit something is
not proven: three attempts said so and ended as drafts at 178 to 509 of 1320
seconds (issue #2203).
A first stop whose report proves every criterion but whose session made no
commit at all is sent on once while less than half the time is used: two
attempts ended unfinished that way at 179 and 192 of 1320 seconds (issue #3442).
It is sent on again, up to three times, since three attempts sent on once
stopped again with no commit, saying the branch already held it (issue #3546).
OpenCode and Hermes have no such hook: ``acp/carry_on.py`` asks this guard at
the end of each of their turns instead, since an OpenCode attempt ended after
238 of 1031 seconds with nothing done (issue #3367). The Claude library is
therefore loaded only when the hook table is built.
A stop that leaves changes uncommitted in the working copy is sent on while
less than half the time is used, since an attempt whose report proved every
criterion ended unfinished at 477 of 1320 seconds (issue #4066).
A proven stop whose report prose the pull request body check would refuse is
sent on while less than half the time is used, since an attempt stopped at 517
of 1320 seconds and its pull request opened as a draft (issue #4117).
A stop with no commit after such a prose rewrite is still sent on, since two
attempts rewrote their prose and ended with no commit (issue #4170).
A stop whose last message holds the report while the report file is missing is
sent on while less than half the time is used, since an attempt ended that way
unfinished at 188 of 1320 seconds (issue #4510).
A second proven stop with no commit may end when the branch was already ahead
of main at the start, since a test written only to make a commit turned one
pull request red (issue #5276).
"""

from __future__ import annotations

import importlib
import json
import pathlib
import re
import subprocess
import time
from typing import TYPE_CHECKING, Final, cast

from dev_org.adapters.agents.report_prose import MAX_SENTENCE_WORDS, prose_faults
from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    from collections.abc import Callable

    from claude_agent_sdk import HookMatcher
    from claude_agent_sdk.types import HookContext, HookEvent, HookInput, HookJSONOutput

#: Below this much engine time left, a stop is always allowed: finishing the
#: report and leaving a clean tree matters more than one more step.
MIN_LEFT_S: Final = 300.0

#: How many stops in a row with no new commit are sent on while the attempt
#: has used less than half its time (issue #1639).
EARLY_REPEATS: Final = 3

#: An acceptance criterion's line in an issue body: ``- [ ] 1. ...``.
_CRITERION = re.compile(r"^\s*[-*]\s*\[[ xX]\]\s*(\d+)\.", re.MULTILINE)

#: The engine budget as the delivery writes it: ``1289s``.
_BUDGET = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*s\s*$")


#: Words in which an engine admits its work is not proven or not finished:
#: ``I have not proven that ...`` (issue #2203).
_ADMITS_UNFINISHED = re.compile(
    r"\b(?:have|has|did|could)\s*(?:not|n't)\s+(?:yet\s+)?"
    r"(?:proven|proved|prove|verified|verify|confirmed|confirm|finished|finish|tested|test)\b"
    r"|\bnot\s+yet\s+(?:proven|proved|verified|confirmed|finished|done|tested)\b",
    re.IGNORECASE,
)


def admitted_gap(last_words: str) -> str | None:
    """The phrase in which the engine's last message admits unproven work, or None."""
    match = _ADMITS_UNFINISHED.search(last_words)
    return match.group(0) if match else None


#: Paths a session may leave uncommitted: its report and tool caches.
_IGNORED = (".devorg", ".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__", ".venv")

#: The width of the two status letters and the space before a path in ``git status --porcelain``.
_STATUS_WIDTH: Final = 3

#: How many uncommitted paths the message names before it says "and more".
_SHOWN_PATHS: Final = 5


def uncommitted_paths(workspace: str) -> list[str]:
    """The tracked paths the working copy changed but did not commit (empty when unreadable).

    Only a workspace with its own ``.git`` is read, never a repository above it.
    """
    if not (pathlib.Path(workspace) / ".git").exists():
        return []
    try:
        done = subprocess.run(
            ["/usr/bin/env", "git", "status", "--porcelain", "--untracked-files=no"],
            cwd=workspace,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError, subprocess.TimeoutExpired:
        return []
    if done.returncode != 0:
        return []
    paths = [line[_STATUS_WIDTH:].strip() for line in done.stdout.splitlines() if len(line) > _STATUS_WIDTH]
    return [p for p in paths if not any(part in _IGNORED for part in pathlib.PurePath(p).parts)]


def ahead_of_main(workspace: str) -> bool:
    """Whether the workspace's head holds commits origin's main lacks (False when unreadable, issue #5276).

    Only a workspace with its own ``.git`` is read, never a repository above it.
    """
    if not (pathlib.Path(workspace) / ".git").exists():
        return False
    try:
        done = subprocess.run(
            ["/usr/bin/env", "git", "rev-list", "--count", "origin/main..HEAD"],
            cwd=workspace,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    return done.returncode == 0 and done.stdout.strip() not in {"", "0"}


#: The opening of a report written as a reply: ``{"intent": [`` or ``{"schema": ...``.
_REPLY_REPORT = re.compile(r'\{\s*"(?:schema|intent|changed|weak_points|criteria)"\s*:')


def report_in_reply(last_words: str) -> bool:
    """Whether the engine's last message holds a report as JSON (issue #4510)."""
    return _REPLY_REPORT.search(last_words) is not None


def report_on_disk(workspace: str) -> bool:
    """Whether the workspace holds a report file that reads as a JSON object."""
    try:
        report = json.loads((pathlib.Path(workspace) / ".devorg" / "report.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return False
    return isinstance(report, dict)


def criteria_numbers(mandate: str) -> list[str]:
    """The numbers of the acceptance criteria the mandate lists, in order."""
    return list(dict.fromkeys(_CRITERION.findall(mandate)))


def budget_seconds(budget: str) -> float | None:
    """The engine's time in seconds from a budget such as ``1289s``, or None."""
    match = _BUDGET.match(budget)
    return float(match.group(1)) if match else None


def open_criteria(workspace: str, numbers: list[str]) -> list[str]:
    """The criteria with no evidence in the workspace's report (all, without one)."""
    try:
        report = json.loads((pathlib.Path(workspace) / ".devorg" / "report.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return list(numbers)
    criteria = report.get("criteria") if isinstance(report, dict) else None
    if not isinstance(criteria, dict):
        return list(numbers)
    return [n for n in numbers if not _proves(workspace, criteria.get(n))]


def _proves(workspace: str, evidence: object) -> bool:
    """Whether one criterion's evidence names a test that exists (issue #2082).

    An attempt wrote a report naming tests it had not written and stopped at
    280 of 1320 seconds, so its delivery became a draft. Evidence in the
    ``path::test`` form counts only when that file holds that test.
    """
    if not isinstance(evidence, str) or not evidence.strip():
        return False
    path, sep, rest = evidence.strip().partition("::")
    if not sep:
        return True  # free-form evidence: nothing to check it against
    name = rest.rsplit("::", 1)[-1].split("[", 1)[0].strip()
    try:
        text = (pathlib.Path(workspace) / path.strip()).read_text(encoding="utf-8")
    except OSError, ValueError:
        return False
    return bool(name) and re.search(rf"\bdef {re.escape(name)}\b", text) is not None


class StopGuard:
    """Decide whether one delivery session may end its turn.

    The guard remembers the head commit at the last stop (or at the start).
    A stop that added no commit since then is blocked only once: the next
    stop at the same commit is allowed, so an engine that is truly stuck is
    never held in a loop, while one that stops seconds after it starts is
    still told to continue (issue #1488).
    """

    def __init__(
        self,
        *,
        workspace: str,
        criteria: list[str],
        deadline: float | None,
        head: Callable[[str], str],
        budget_s: float | None = None,
    ) -> None:
        """Hold the delivery's facts; ``deadline`` is on :func:`time.monotonic`'s clock."""
        self.workspace = workspace
        #: Lists the workspace's changes not yet committed (issue #4066).
        self.loose: Callable[[str], list[str]] = uncommitted_paths
        self.criteria = criteria
        self.deadline = deadline
        self.head = head
        self.budget_s = budget_s
        self.last_head = self._head()
        self.start_head = self.last_head  # the head before the session's first step
        #: Whether the branch held work from an earlier attempt at the start (issue #5276).
        self.inherited = ahead_of_main(workspace)
        self.blocked_at: str | None = None  # the head at the last blocked stop
        self.repeats = 0  # blocked stops in a row at that same head
        self.told_uncommitted = False  # the last blocked stop was for a missing commit
        self.told_prose = False  # a stop was sent on to rewrite the report's prose (issue #4170)
        self.told_reply_report = 0  # stops sent on to write a report found only in the reply (issue #4510)

    @classmethod
    def for_delivery(
        cls, *, mandate: str, budget: str, workspace: str, head: Callable[[str], str]
    ) -> StopGuard:
        """The guard for one delivery, read from its mandate and budget."""
        seconds = budget_seconds(budget)
        deadline = None if seconds is None else time.monotonic() + seconds
        return cls(
            workspace=workspace,
            criteria=criteria_numbers(mandate),
            deadline=deadline,
            head=head,
            budget_s=seconds,
        )

    def _head(self) -> str:
        """The workspace's head commit, or an empty string when it cannot be read."""
        try:
            return self.head(self.workspace)
        except EngineError, OSError:  # an unreadable head only lets the session end
            return ""

    def _early(self, left: float) -> bool:
        """Whether the attempt has used less than half its engine time."""
        return self.budget_s is not None and left > self.budget_s / 2

    def block_reason(self, last_words: str = "") -> str | None:
        """Why the stop is blocked, or None when the session may end.

        ``last_words`` is the engine's final message before the stop; when it
        admits unproven work early on, a fully proven report does not end it.
        """
        head, previous = self._head(), self.last_head
        self.last_head = head
        if self.deadline is None:
            return None
        left = self.deadline - time.monotonic()
        misplaced = self._reply_report_reason(last_words, left)
        if misplaced is not None:
            return misplaced
        if not self.criteria:
            return self._uncounted_reason(head, previous, left)
        return self._counted_reason(head, previous, left, last_words)

    def _reply_report_reason(self, last_words: str, left: float) -> str | None:
        """Why a stop whose report is only in its reply may not end yet, or None (issue #4510).

        An issue #3858 attempt ended unfinished at 188 of 1320 seconds with its
        report as its last message, so the delivery found no report file. While
        early, such a stop is sent on up to ``EARLY_REPEATS`` times.
        """
        if self.told_reply_report >= EARLY_REPEATS or left <= MIN_LEFT_S or not self._early(left):
            return None
        if not report_in_reply(last_words) or report_on_disk(self.workspace):
            return None
        self.told_reply_report += 1
        return _reply_report_message(left)

    def _may_repeat(self, left: float) -> bool:
        """Whether a stop with no new commit may be sent on once more (issue #1639)."""
        return self._early(left) and self.repeats < EARLY_REPEATS

    def _counted_reason(self, head: str, previous: str, left: float, last_words: str) -> str | None:
        """Why a turn with numbered criteria may not end yet, or None."""
        stalled = head == previous and self.blocked_at == head
        if stalled and not self._may_repeat(left):
            return None  # told already and nothing moved: let it end
        reason = self._first_rule(left, last_words, stalled=stalled)
        uncommitted = None if reason else self._uncommitted_reason(head, left)
        self.told_uncommitted = uncommitted is not None
        reason = reason or uncommitted
        if reason is None or left <= MIN_LEFT_S:
            return None
        self.repeats = self.repeats + 1 if stalled else 0
        self.blocked_at = head
        return reason

    def _first_rule(self, left: float, last_words: str, *, stalled: bool) -> str | None:
        """The first refusal rule that applies: open criteria, then an admitted gap."""
        missing = open_criteria(self.workspace, self.criteria)
        if missing:
            return _open_reason(missing, left, stalled=stalled)
        if not self._early(left):
            return None
        admitted = admitted_gap(last_words)
        if admitted is not None:
            return _admitted_reason(admitted, left)
        loose = self.loose(self.workspace)
        if loose:
            return _loose_reason(loose, left)
        prose = prose_faults(self.workspace)
        self.told_prose = self.told_prose or bool(prose)
        return _prose_reason(prose, left) if prose else None

    def _uncommitted_reason(self, head: str, left: float) -> str | None:
        """Why a proven first stop with no commit at all may not end yet, or None (issue #3442).

        Two issue #3424 attempts wrote a report whose tests already existed,
        made no commit, and stopped at 179 and 192 of 1320 seconds, so the
        delivery ended unfinished. Three issue #3536 attempts, sent on once,
        stopped again at 121 to 164 seconds saying the branch already held the
        change (issue #3546). So while early, such a stop is sent on again,
        up to ``EARLY_REPEATS`` times, asking for a commit that pins the change.
        A stop sent on by another rule first may end here, unless that rule only
        asked for the report's prose to be rewritten: two attempts rewrote it,
        made no commit, and ended unfinished at 157 and 510 of 1320 seconds
        (issue #4170).
        A branch already ahead of main at the start holds an earlier attempt's
        work, so a second stop there may end: asking it for a pinning test made
        one attempt add a hurried test that turned its pull request red (issue #5276).
        """
        again = self.blocked_at is not None
        if again and self.inherited:
            return None
        gave_way = again and not self.told_uncommitted and not self.told_prose
        if gave_way or head != self.start_head or not self._early(left):
            return None
        return _uncommitted_message(left, again=again)

    def _uncounted_reason(self, head: str, previous: str, left: float) -> str | None:
        """Why a turn with no numbered criteria may not end yet, or None (issue #1782).

        A turn such as the rebase hand-back lists no criteria, so nothing in the
        report can show it done. Once, while it has used less than half its
        time and added no commit, it is told to check its work and continue.
        """
        if head != previous or self.blocked_at is not None or not self._early(left):
            return None
        self.blocked_at = head
        return (
            f"You stopped with no new commit and about {int(left // 60)} minutes left, "
            "well over half your time. Check the task again: if work remains, do it "
            "and commit it; if nothing is needed, say exactly why and stop."
        )

    async def on_stop(
        self, hook_input: HookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        """The ``Stop`` hook: block with the reason, or let the session end."""
        last_words = cast("dict[str, object]", hook_input).get("last_assistant_message")
        reason = self.block_reason(last_words if isinstance(last_words, str) else "")
        return {} if reason is None else {"decision": "block", "reason": reason}

    def hooks(self) -> dict[HookEvent, list[HookMatcher]]:
        """The SDK hook table that runs this guard on every stop."""
        matcher: type[HookMatcher] = importlib.import_module("claude_agent_sdk").HookMatcher
        return {"Stop": [matcher(hooks=[self.on_stop])]}


def _admitted_reason(phrase: str, left: float) -> str:
    """The message for an engine whose own words admit unproven work (issue #2203)."""
    return (
        f'Your last message says "{phrase}", so the work is not finished, and about '
        f"{int(left // 60)} minutes are left, well over half your time. Prove that "
        "point now: run or write the test that shows it, commit it, and update "
        "`.devorg/report.json`. Stop only when nothing you would call unproven "
        "remains, or say exactly why it cannot be proven here."
    )


def _reply_report_message(left: float) -> str:
    """The message for a stop whose report is in its reply but not in the report file."""
    return (
        f"Your last message holds the delivery's report, but `.devorg/report.json` does "
        f"not, and about {int(left // 60)} minutes are left, well over half your time. "
        "The delivery reads only that file, so without it the work ends unfinished. "
        "Write the report there with your file tool, check every criterion it names, then stop."
    )


def _loose_reason(paths: list[str], left: float) -> str:
    """The message for a stop that leaves changes uncommitted early on (issue #4066)."""
    shown = ", ".join(paths[:_SHOWN_PATHS]) + (" and more" if len(paths) > _SHOWN_PATHS else "")
    return (
        f"You stopped with changes not committed ({shown}) and about {int(left // 60)} "
        "minutes left, well over half your time. Uncommitted work is lost and the "
        "delivery ends unfinished. Finish that work, run its tests, and commit it "
        "with `git add <files>`; remove what does not belong. Stop with a clean tree."
    )


def _prose_reason(faults: list[str], left: float) -> str:
    """The message for a proven report whose prose would make the pull request a draft (issue #4117)."""
    shown = "; ".join(faults[:_SHOWN_PATHS]) + ("; and more" if len(faults) > _SHOWN_PATHS else "")
    return (
        f"Your report proves every criterion, but its prose would turn the pull request "
        f"into a draft: {shown}. About {int(left // 60)} minutes are left, well over half "
        "your time. Rewrite those strings in `.devorg/report.json`: one sentence per line, "
        f"each under {MAX_SENTENCE_WORDS} words, then stop."
    )


def _uncommitted_message(left: float, *, again: bool) -> str:
    """The message for a stop whose report is proven but whose session added no commit."""
    if again:
        return (
            f"You stopped again with no commit and about {int(left // 60)} minutes left, "
            "well over half your time. A session with no commit has no pull request to "
            "open, so the delivery ends unfinished. If the branch already holds the "
            "change, write a test that pins each criterion on it, commit that test, and "
            "point `.devorg/report.json` at it; otherwise make the change and commit it."
        )
    return (
        f"Your report proves every criterion, but this session has made no commit and "
        f"about {int(left // 60)} minutes are left, well over half your time. Check the "
        "issue again: if a criterion's change is not on the branch yet, make it, prove "
        "it with a test and commit it; if the branch already holds all of it, say "
        "exactly which commit does, and stop."
    )


def _open_reason(missing: list[str], left: float, *, stalled: bool) -> str:
    """The message for a stop while criteria still have no evidence."""
    if stalled:
        return (
            f"You stopped again with no new commit, but criteria {', '.join(missing)} "
            f"have no evidence in `.devorg/report.json` and about {int(left // 60)} "
            "minutes are left, well over half your time. If the change is already "
            "on the branch, prove each criterion with a test, commit it, and write "
            "the report; otherwise take the next open criterion."
        )
    return (
        f"Acceptance criteria {', '.join(missing)} still have no evidence in "
        f"`.devorg/report.json`, and about {int(left // 60)} minutes are left. "
        "Evidence is a `path::test` that exists in the workspace. "
        "The whole issue is the goal of this session: take the next open "
        "criterion, commit each small step, and update the report as each "
        "criterion is proven."
    )
