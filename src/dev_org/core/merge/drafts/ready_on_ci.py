"""A draft that only the local run failed turns ready on a green CI (issue #1199).

An attempt's local run of the whole suite shares this machine with other
lanes and can fail on a few tests the change never touched, while CI passes
every check on the same branch. When every acceptance criterion has a named
test that passed in the local run, the draft is kept with the reason
:data:`WAITING_ON_CI`. Each look then asks CI about the draft's head: on a
green CI the delivery's own text keeps every section but its criteria, which
read as checked by CI (issue #2293), the draft labels come off, the pull request turns ready, and
``delivery.ready_on_ci`` records the head and the local failures it
overrode. On a red CI the draft stays a draft and its text names CI's
failing checks, unless every failing test also failed on main at the
draft's base: then the draft is brought up to date with main and keeps
waiting, and ``ci.red_from_main`` is written instead of ``delivery.ci_red``,
so no diagnosis starts for main's own red (issue #3356). A leak finding of the
secret scan that main's scan also reports counts the same, but the draft is
brought up to date only once main passes that scan (issue #5680). No check is weakened: CI is already required
before merge.
A red draft whose head lacks a main commit that changed how the checks are
chosen (:data:`PLAN_FILES`) is brought up to date and checked once more the
same way, since its red may be a fix main already has (issue #6121).
A draft whose head moved is judged on its new head instead (issue #2925).

A criterion without a passing named test never takes this path, and neither
does a change to CI's own workflow files, since CI would then judge itself.

This module is pure policy over contracts (ADR-DEV-012): it names what it
needs from the gateway, never how GitHub reports checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.merge.ci.ci_reason_lines import reasons_by_check
from dev_org.core.merge.drafts.draft_promote import promote
from dev_org.model.board import issue_line

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The reason a kept draft carries while it waits for CI to judge its head.
WAITING_ON_CI = "waiting on CI"

#: The reason of a draft whose local checks passed, or were skipped as late, while a criterion
#: names no test (issue #4675). It waits on CI like :data:`WAITING_ON_CI`; it is never ``failed``.
CRITERIA_UNPROVEN = "criteria unproven"

#: Where CI's own workflow files live; a change there never takes this path.
WORKFLOW_PREFIX = ".github/workflows/"

#: The event that records a draft turned ready on CI's evidence.
READY_EVENT = "delivery.ready_on_ci"

#: Check conclusions that count as passed.
_PASSED = frozenset({"success", "neutral", "skipped"})
#: Check states that mean CI has not finished yet.
_PENDING = frozenset({"", "pending", "queued", "in_progress", "waiting", "requested", "expected"})

#: The outcomes of one look at a waiting draft.
WAITING = "waiting"
READY = "ready"
KEPT_DRAFT = "kept_draft"
REFUSED = "refused"
#: The draft was closed, merged or turned ready by someone else: nothing is left to judge (issue #1367).
GONE = "gone"
#: A red-main mend CI passed but GitHub refused to turn ready: it keeps waiting (issue #4656).
GREEN_DRAFT = "green_draft"

#: The event a look writes when it forgets a draft that is no longer waiting.
GONE_EVENT = "delivery.ci_wait_dropped"

#: The event a look writes when a waiting draft's branch has a new head, which it then judges.
MOVED_EVENT = "delivery.ci_wait_moved"


@runtime_checkable
class CiChecks(Protocol):
    """What the look needs from the gateway: CI's checks on one commit."""

    def check_conclusions(self, *, sha: str) -> Mapping[str, str]:
        """Return each check's name and its conclusion, or its state while running."""
        ...


@runtime_checkable
class PrHeads(Protocol):
    """What the look needs to tell a draft still waiting from one closed, merged or moved on."""

    def pr_head(self, *, pr: str) -> Mapping[str, object]:
        """Return its ``state``, ``merged``, ``head`` and ``draft``, and whether it ``conflicts``."""
        ...


#: The event a look writes when a red draft failed only where main failed, so it keeps waiting.
#: It is the red-CI sweep's own event (issue #2019), so no diagnosis starts for it (issue #3356).
FROM_MAIN_EVENT = "ci.red_from_main"


@runtime_checkable
class MainReds(Protocol):
    """What the look needs to tell a red that was main's own, and to bring the draft up to date."""

    def red_only_from_main(self, *, pr: str) -> bool:
        """Whether every failure the pull request names was also main's, at its base or later."""
        ...

    def waits_for_main_scan(self, *, pr: str) -> bool:
        """Whether the pull request must wait until main passes the secret scan again (issue #5680)."""
        ...

    def rebase_pr(self, *, pr: str) -> bool:
        """Bring the pull request up to date with main; False when GitHub refused."""
        ...


#: The files on main that decide which checks a pull request gets: the check plan, the change
#: sorter, the CI workflow and the type checker's settings (issue #6121).
PLAN_FILES = (
    "src/dev_org/core/delivery/checks/module_tests.py",
    "scripts/ci_changes.py",
    ".github/workflows/checks.yml",
    "pyproject.toml",
)

#: Why a red draft was brought up to date when main changed how its checks are chosen.
PLAN_CHANGED = "main changed how the checks are chosen"


@runtime_checkable
class PlanChanges(Protocol):
    """What the look needs to bring a draft checked under main's old plan up to date (issue #6121)."""

    def main_changed_since_head(self, *, pr: str, paths: tuple[str, ...]) -> bool:
        """Whether main has commits the pull request's head lacks that change one of ``paths``."""
        ...

    def rebase_pr(self, *, pr: str) -> bool:
        """Bring the pull request up to date with main; False when GitHub refused."""
        ...


@dataclass(frozen=True)
class WaitingDraft:
    """A kept draft whose only failure is the local run of the whole suite.

    ``criteria`` maps each acceptance criterion's number to the named test
    that passed in the local run; ``local_failures`` are the tests the local
    run failed on, which CI's green result overrides.
    """

    pr: str
    head: str
    criteria: Mapping[str, str]
    closing_line: str
    local_failures: tuple[str, ...] = field(default=())
    #: The tests that turned main red, when this draft mends a red main (issue #4656).
    mends: tuple[str, ...] = field(default=())
    #: The criteria no named test proved, when the local checks passed (issue #4675).
    unproven: tuple[str, ...] = field(default=())


def waiting_reason(
    *,
    criteria: Mapping[str, str | None],
    local_run_passed: bool,
    changed_files: tuple[str, ...],
) -> str | None:
    """:data:`WAITING_ON_CI` when the draft may wait for CI, else None.

    Only a red local run with every criterion proven by a named passing
    test qualifies; a change to CI's own workflow files never does.
    """
    if local_run_passed or not criteria:
        return None
    if any(not test for test in criteria.values()):
        return None
    if any(path.startswith(WORKFLOW_PREFIX) for path in changed_files):
        return None
    return WAITING_ON_CI


#: The headings a delivery's text may give its criteria section, in lower case.
_CRITERIA_HEADINGS = ("## acceptance criteria", "## criteria")


def _criteria_lines(draft: WaitingDraft) -> list[str]:
    """The criteria as checked by CI, and the note on the local failures CI overrode."""
    lines = [_criterion_line(draft, number, test) for number, test in sorted(draft.criteria.items())]
    if draft.local_failures:
        lines += ["", "The local run of the whole suite failed on tests this change did not touch:", ""]
        lines += [f"- `{name}`" for name in draft.local_failures]
        lines += ["", f"CI passed every check on {draft.head}, so CI's result is the evidence."]
    return lines


def _criterion_line(draft: WaitingDraft, number: str, test: str) -> str:
    """One criterion as checked by CI; one no named test proved says so (issue #4675)."""
    if number in draft.unproven:
        return f"- [x] {number}. No named test proved it; CI passed every check on {draft.head}."
    return f"- [x] {number}. `{test}` (checked by CI on {draft.head})"


def ready_body(draft: WaitingDraft, body: str = "") -> str:
    """The delivery's own text ``body`` with only its criteria section as checked by CI (issue #2293).

    The Intent and every other section stay word for word. A text without a
    criteria section gets one above the closing line, which appears once.
    The status lines dev-org wrote above the first section, such as
    ``Status: waiting on CI.``, are dropped: they described the draft (issue #2309).
    So are its next step and the line that kept its issue open (issue #3307).
    An adopted draft, whose criteria nobody recorded, keeps its own text when
    that text says work is left: a green CI does not finish the issue then.
    """
    if not draft.criteria and issue_line.left_open(body):
        return body.rstrip() + "\n"
    text = issue_line.finished(body, draft.closing_line)
    rows = _from_first_section(text.splitlines())
    start = next((i for i, row in enumerate(rows) if row.strip().lower() in _CRITERIA_HEADINGS), None)
    if start is None:
        return "\n".join(_above_closing(rows, draft)) + "\n"
    end = _section_end(rows, start + 1, draft.closing_line)
    kept = [*rows[:start], rows[start], "", *_criteria_lines(draft), "", *rows[end:]]
    return "\n".join(kept) + "\n"


def _from_first_section(rows: list[str]) -> list[str]:
    """``rows`` from the first ``## `` heading on, or all of them when there is none."""
    first = next((i for i, row in enumerate(rows) if row.startswith("## ")), 0)
    return rows[first:]


def _section_end(rows: list[str], first: int, closing_line: str) -> int:
    """Where the section starting at ``first`` ends: the next heading or the closing line."""
    for i in range(first, len(rows)):
        if rows[i].startswith("## ") or rows[i].strip() == closing_line:
            return i
    return len(rows)


def _above_closing(rows: list[str], draft: WaitingDraft) -> list[str]:
    """``rows`` with a new criteria section put just above the closing line, or at the end."""
    at = next((i for i, row in enumerate(rows) if row.strip() == draft.closing_line), len(rows))
    head = "\n".join(rows[:at]).rstrip().splitlines()
    section = ["## Acceptance criteria", "", *_criteria_lines(draft), ""]
    return [*head, *([""] if head else []), *section, *rows[at:]]


def red_body(draft: WaitingDraft, failing: tuple[str, ...]) -> str:
    """The text a draft keeps when CI fails: a status line saying it is not ready, and the failing checks."""
    lines = [
        f"Status: checks failed. CI failed on {draft.head}; the change is not ready.",
        "",
        f"Kept as a draft: CI failed on {draft.head}.",
        "",
        "Failing checks:",
        "",
    ]
    lines += [f"- {name}" for name in failing]
    return "\n".join(lines)


def _now(gateway: object, draft: WaitingDraft) -> Mapping[str, object]:
    """The pull request as it stands now: state, head and text, or nothing the gateway cannot tell."""
    return gateway.pr_head(pr=draft.pr) if isinstance(gateway, PrHeads) else {}


def _gone(now: Mapping[str, object]) -> str | None:
    """Why the pull request no longer waits (merged, closed or ready), or None while it does."""
    if now.get("merged"):
        return "merged"
    if str(now.get("state") or "open") != "open":
        return "closed"
    if now.get("draft") is False:  # a gateway that does not say leaves the draft waiting
        return "turned ready"
    return None


def _on_head(now: Mapping[str, object], draft: WaitingDraft) -> WaitingDraft:
    """``draft`` on the head its branch has now; the same draft while the head stands (issue #2925)."""
    head = str(now.get("head") or "")
    return replace(draft, head=head) if head and head != draft.head else draft


def in_conflict(gateway: object, draft: WaitingDraft) -> bool:
    """Whether ``draft`` still waits on its head but conflicts with main, so CI never runs (issue #2920).

    A draft whose head moved is not judged here: the look first follows it to
    the new head, and the next round then asks about a conflict there.
    """
    now = _now(gateway, draft)
    waits_here = _gone(now) is None and _on_head(now, draft) == draft
    return waits_here and bool(now.get("conflicts"))


def look(gateway: object, draft: WaitingDraft, emit: Callable[[str, dict[str, object]], None]) -> str:
    """Judge one waiting draft on CI's checks for the head it has now; return the outcome."""
    if not isinstance(gateway, CiChecks):
        return WAITING
    now = _now(gateway, draft)
    gone = _gone(now)
    if gone:
        emit(GONE_EVENT, {"pr": draft.pr, "head": draft.head, "reason": gone})
        return GONE
    current = _on_head(now, draft)
    if current != draft:
        emit(MOVED_EVENT, {"pr": draft.pr, "head": current.head, "from": draft.head})
    return _judge(gateway, current, emit, body=str(now.get("body") or ""))


def _judge(
    gateway: CiChecks, draft: WaitingDraft, emit: Callable[[str, dict[str, object]], None], *, body: str = ""
) -> str:
    """Judge a draft still open on its head by CI's checks there; ``body`` is its text now."""
    checks = gateway.check_conclusions(sha=draft.head)
    if not checks:
        return WAITING
    failing = tuple(sorted(n for n, c in checks.items() if c not in _PASSED and c not in _PENDING))
    if failing:
        return _red(gateway, draft, failing, emit)
    if any(c in _PENDING for c in checks.values()):
        return WAITING
    return _turn_ready(gateway, draft, emit, body=body)


def _turn_ready(
    gateway: object, draft: WaitingDraft, emit: Callable[[str, dict[str, object]], None], *, body: str
) -> str:
    """Turn a draft CI passed ready, naming what it mended; a refused mend tries again (issue #4656)."""
    why = promote(gateway, pr=draft.pr, body=ready_body(draft, body))
    if why:
        emit("delivery.ready_on_ci_refused", {"pr": draft.pr, "head": draft.head, "error": why})
        return GREEN_DRAFT if draft.mends else REFUSED
    ready: dict[str, object] = {
        "pr": draft.pr,
        "head": draft.head,
        "local_failures": list(draft.local_failures),
    }
    if draft.mends:
        ready["mends"] = list(draft.mends)
    emit(READY_EVENT, ready)
    return READY


def _red(
    gateway: CiChecks,
    draft: WaitingDraft,
    failing: tuple[str, ...],
    emit: Callable[[str, dict[str, object]], None],
) -> str:
    """Judge a draft CI failed on: main's own red keeps it waiting, any other is the delivery's."""
    if _left_to_main(gateway, draft):
        emit(FROM_MAIN_EVENT, {"pr": draft.pr, "head": draft.head, "failing": list(failing)})
        return WAITING  # the next look follows the updated head (issue #3356)
    if _refreshed_for_plan(gateway, draft):
        emit(
            FROM_MAIN_EVENT,
            {"pr": draft.pr, "head": draft.head, "failing": list(failing), "why": PLAN_CHANGED},
        )
        return WAITING
    edit = getattr(gateway, "edit_pr_body", None)
    if callable(edit):
        edit(pr=draft.pr, body=red_body(draft, failing))
    red: dict[str, object] = {"pr": draft.pr, "head": draft.head, "failing": list(failing)}
    emit("delivery.ci_red", red | {"reasons": _failure_reasons(gateway, draft.pr)})
    return KEPT_DRAFT


def _failure_reasons(gateway: object, pr: str) -> dict[str, list[str]]:
    """Each failed check's log lines that say what failed; none when unreadable (issue #5151)."""
    jobs = getattr(gateway, "failed_check_jobs", None)
    if not callable(jobs):
        return {}
    try:
        return reasons_by_check(jobs(pr=pr))
    except RuntimeError, OSError, ValueError:
        return {}


def _left_to_main(gateway: object, draft: WaitingDraft) -> bool:
    """Whether ``draft`` was red only from main and is brought up to date with it (issue #3356).

    While main still fails the secret scan the draft is left as it is: an
    update then would only fail the scan again (issue #5680).

    A gateway that cannot tell, an unknown answer, or a refused update
    leaves the red the delivery's own, as before.
    """
    if not isinstance(gateway, MainReds):
        return False
    try:
        if not gateway.red_only_from_main(pr=draft.pr):
            return False
        return gateway.waits_for_main_scan(pr=draft.pr) or gateway.rebase_pr(pr=draft.pr)
    except RuntimeError, OSError, ValueError:
        return False


def _refreshed_for_plan(gateway: object, draft: WaitingDraft) -> bool:
    """Whether ``draft`` ran under a check plan main has changed since, and is updated (issue #6121).

    A head brought up to date holds main's change, so the gateway answers no
    for it: a draft red again on that head is kept red, and the rule runs
    once per head. A gateway that cannot tell, or a refused update, leaves
    the red the delivery's own.
    """
    if not isinstance(gateway, PlanChanges):
        return False
    try:
        if not gateway.main_changed_since_head(pr=draft.pr, paths=PLAN_FILES):
            return False
        return gateway.rebase_pr(pr=draft.pr)
    except RuntimeError, OSError, ValueError:
        return False


def look_all(
    gateway: object,
    drafts: tuple[WaitingDraft, ...],
    emit: Callable[[str, dict[str, object]], None],
) -> dict[str, str]:
    """Judge every waiting draft once; map each pull request to its outcome."""
    return {draft.pr: look(gateway, draft, emit) for draft in drafts}
