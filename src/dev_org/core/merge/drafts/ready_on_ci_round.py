"""The loop's round turns waiting drafts ready on a green CI (issue #1264).

Issue #1199 wrote the policy (:mod:`dev_org.core.merge.drafts.ready_on_ci`) but nothing
called it. This module wires it in two places. When a delivery ends on a
draft whose local run failed only on tests outside its own change, while
every criterion has a passing named test, the draft is kept with the reason
:data:`~dev_org.core.merge.drafts.ready_on_ci.WAITING_ON_CI` and remembered here. Each
loop round then looks at every waiting draft once: a green CI turns it
ready, a red CI keeps it a draft and forgets it, a running CI keeps it
waiting. A draft whose branch moved is kept on its new head (issue #2925).

The waiting drafts are kept in a file in the state folder (issue #1272): the
loop restarts gracefully after most merges, and a register held only in
memory forgot every draft registered before the restart.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import ready_on_ci
from dev_org.core.merge.main_watch import mend_ready
from dev_org.foundation.state import forms
from dev_org.model.board import issue_line
from dev_org.model.board.board_holds import closed_by_body
from dev_org.model.board.lifecycle import OUTCOME_FAILED
from dev_org.model.results.verdicts import SKIPPED_HERE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue
    from dev_org.model.board.lifecycle import AttemptOutcome

#: The reason a draft carries when its checks failed and it does not wait on CI.
CHECKS_FAILED = "checks failed"

#: The event each look at a waiting draft writes, so the round is seen running (issue #1272).
LOOK_EVENT = "delivery.waiting_on_ci"

#: The event a look writes when CI failed on a waiting draft's head.
RED_EVENT = "delivery.ci_red"

#: The reason the loop skips an issue whose draft waits on CI (issue #1322).
DRAFT_WAITS = "its draft waits on CI"


def _read_names(path: Path) -> dict[str, str]:
    """The text-to-text map kept in ``path``; empty when it is missing or damaged."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


class WaitingDrafts:
    """The drafts waiting on CI, shared by the delivery lanes and the loop.

    They are kept in ``path`` (the state folder's file when None), so a
    restarted loop reads back every draft registered before it stopped.
    """

    def __init__(self, path: Path | None = None) -> None:
        """Keep the drafts in ``path``, or in the state folder's file."""
        self._lock = threading.Lock()
        self._path = path

    def _file(self) -> Path:
        return self._path if self._path is not None else forms.waiting_on_ci_path()

    def _read(self) -> dict[str, ready_on_ci.WaitingDraft]:
        try:
            raw = json.loads(self._file().read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        drafts: dict[str, ready_on_ci.WaitingDraft] = {}
        for item in raw if isinstance(raw, list) else []:
            try:
                item["local_failures"] = tuple(item.get("local_failures") or ())
                item["mends"] = tuple(item.get("mends") or ())
                item["unproven"] = tuple(item.get("unproven") or ())
                draft = ready_on_ci.WaitingDraft(**item)
            except TypeError, AttributeError:
                continue
            drafts[draft.pr] = draft
        return drafts

    def _write(self, drafts: dict[str, ready_on_ci.WaitingDraft]) -> None:
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [asdict(draft) | {"criteria": dict(draft.criteria)} for draft in drafts.values()]
        spare = path.with_suffix(".tmp")
        spare.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        spare.replace(path)

    def add(self, draft: ready_on_ci.WaitingDraft) -> None:
        """Remember ``draft``; a later attempt on the same pull request replaces it."""
        with self._lock:
            drafts = self._read()
            drafts[draft.pr] = draft
            self._write(drafts)

    def move(self, pr: str, *, old: str, new: str) -> None:
        """Wait on head ``new`` for ``pr``; a draft registered on another head than ``old`` stands."""
        with self._lock:
            drafts = self._read()
            draft = drafts.get(pr)
            if draft is not None and draft.head == old:
                drafts[pr] = replace(draft, head=new)
                self._write(drafts)

    def drop(self, pr: str) -> None:
        """Forget the draft on pull request ``pr``."""
        with self._lock:
            drafts = self._read()
            if drafts.pop(pr, None) is not None:
                self._write(drafts)

    def get(self, pr: str) -> ready_on_ci.WaitingDraft | None:
        """The draft waiting on pull request ``pr``, if any."""
        with self._lock:
            return self._read().get(str(pr))

    def all(self) -> tuple[ready_on_ci.WaitingDraft, ...]:
        """Every draft waiting now."""
        with self._lock:
            return tuple(self._read().values())

    def issues(self) -> frozenset[str]:
        """The issue numbers whose draft waits on CI, read from each draft's closing line (issue #1322)."""
        return frozenset(number for draft in self.all() for number in closed_by_body(draft.closing_line))

    def _red_file(self) -> Path:
        return self._file().with_name(self._file().stem + "-red.json")

    def keep_red(self, pr: str, failing: list[str], reasons: Mapping[str, list[str]] | None = None) -> None:
        """Remember the CI checks that failed on ``pr``, with their failure lines (issues #1322, #5151)."""
        with self._lock:
            red = self._read_red()
            red[str(pr)] = [str(name) for name in failing]
            path = self._red_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(red, indent=1), encoding="utf-8")
            kept = self._read_reasons()
            kept[str(pr)] = {
                str(name): [str(line) for line in lines] for name, lines in (reasons or {}).items()
            }
            self._reasons_file().write_text(json.dumps(kept, indent=1), encoding="utf-8")

    def _reasons_file(self) -> Path:
        return self._file().with_name(self._file().stem + "-red-reasons.json")

    def _read_reasons(self) -> dict[str, dict[str, list[str]]]:
        try:
            raw = json.loads(self._reasons_file().read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        return (
            {str(pr): checks for pr, checks in raw.items() if isinstance(checks, dict)}
            if isinstance(raw, dict)
            else {}
        )

    def red_reasons(self, pr: str) -> dict[str, list[str]]:
        """Each CI check that failed on ``pr`` with the lines of its log naming the failure (issue #5151)."""
        with self._lock:
            checks = self._read_reasons().get(str(pr), {})
        return {
            str(name): [str(line) for line in lines]
            for name, lines in checks.items()
            if isinstance(lines, list)
        }

    def _read_red(self) -> dict[str, list[str]]:
        try:
            raw = json.loads(self._red_file().read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        return (
            {str(k): [str(n) for n in v] for k, v in raw.items() if isinstance(v, list)}
            if isinstance(raw, dict)
            else {}
        )

    def red(self, pr: str) -> list[str]:
        """The CI checks that failed on ``pr`` at its last look, or none."""
        with self._lock:
            return self._read_red().get(str(pr), [])

    def _handback_file(self) -> Path:
        return self._file().with_name(self._file().stem + "-handback.json")

    def _read_handback(self) -> dict[str, str]:
        return _read_names(self._handback_file())

    def _write_handback(self, held: dict[str, str]) -> None:
        path = self._handback_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(held, indent=1), encoding="utf-8")

    def hold_for_handback(self, issue: str, pr: str) -> None:
        """Remember that ``issue``'s kept draft ``pr`` went red, for the CI hand-back (issue #1485)."""
        with self._lock:
            held = self._read_handback()
            held[str(issue)] = str(pr)
            self._write_handback(held)

    def release_handback(self, pr: str) -> None:
        """Forget every issue held for the CI hand-back on pull request ``pr``."""
        with self._lock:
            held = self._read_handback()
            kept = {issue: number for issue, number in held.items() if number != str(pr)}
            if kept != held:
                self._write_handback(kept)
            notes = self._read_notes()
            if notes.pop(str(pr), None) is not None:
                self._write_notes(notes)

    def _notes_file(self) -> Path:
        return self._file().with_name(self._file().stem + "-red-notes.json")

    def _read_notes(self) -> dict[str, str]:
        return _read_names(self._notes_file())

    def _write_notes(self, notes: dict[str, str]) -> None:
        path = self._notes_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(notes, indent=1), encoding="utf-8")

    def note_red(self, pr: str, note: str) -> None:
        """Say where pull request ``pr``'s red CI stands, for the merge pass's text (issue #1493)."""
        with self._lock:
            notes = self._read_notes()
            notes[str(pr)] = note
            self._write_notes(notes)

    def red_note(self, pr: str) -> str:
        """Where pull request ``pr``'s red CI stands, or ``""`` when it is not known to be red."""
        with self._lock:
            return self._read_notes().get(str(pr), "")

    def _conflict_file(self) -> Path:
        return self._file().with_name(self._file().stem + "-conflict.json")

    def keep_conflict(self, pr: str, head: str) -> None:
        """Remember that ``pr`` was handed on for a conflict on ``head`` (issue #2920)."""
        with self._lock:
            heads = _read_names(self._conflict_file())
            heads[str(pr)] = head
            path = self._conflict_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(heads, indent=1), encoding="utf-8")

    def conflict_handed(self, pr: str, head: str) -> bool:
        """Whether ``pr`` was already handed on for a conflict on this same ``head``."""
        with self._lock:
            return bool(head) and _read_names(self._conflict_file()).get(str(pr)) == head

    def handback_issues(self) -> frozenset[str]:
        """The issues whose kept draft went red and waits for the CI hand-back."""
        with self._lock:
            return frozenset(self._read_handback())

    def handback_held(self) -> dict[str, str]:
        """Each issue held for the CI hand-back, with the pull request that holds it (issue #1545)."""
        with self._lock:
            return self._read_handback()


#: The one register this process keeps.
WAITING = WaitingDrafts()


#: What the merge pass said before, and still says about a draft that is not red.
LEFT_FOR_DELIVERY = "the draft advanced inside the stale bound and is left for its delivery"


#: Why a ``criteria unproven`` draft is never released as stale (issue #4675).
UNPROVEN_WAITS = "a criteria-unproven draft waits on CI, which is green or still running; it is never stale"


def unproven_waits(pr: str, register: WaitingDrafts = WAITING) -> bool:
    """Whether ``pr`` is a ``criteria unproven`` draft CI still judges (issue #4675).

    The ready-on-CI round forgets a draft once CI fails it, so a draft still
    in the register has a green CI not yet turned ready, or one still running.
    """
    draft = register.get(pr)
    return draft is not None and bool(draft.unproven)


def left_reason(pr: str, register: WaitingDrafts = WAITING) -> str:
    """The merge pass's reason for leaving a draft that advanced inside the stale bound."""
    if unproven_waits(pr, register):
        return UNPROVEN_WAITS
    return register.red_note(pr) or LEFT_FOR_DELIVERY


def _test_path(name: str) -> str:
    return name.split("::", 1)[0]


def _proven(item: object) -> bool:
    """A criterion its named test passed: ``Checked``, or ``Claimed`` when the checks failed (issue #1272).

    A red local run turns every ``Checked`` into ``Claimed``, so counting only
    the ticked ones meant no draft ever waited on CI.
    """
    line = str(getattr(item, "evidence", ""))
    return bool(getattr(item, "ticked", False)) or line.startswith(("Claimed:", SKIPPED_HERE))


def _skipped_here_only(outcome: AttemptOutcome) -> bool:
    """A failed outcome whose every unticked criterion is a test this machine skipped (issue #1289).

    Its local checks may well have passed, since a skip fails nothing; CI,
    which runs the test, decides it like a ``Claimed`` one.
    """
    unticked = [item for item in outcome.evidence if not item.ticked]
    return (
        outcome.kind == OUTCOME_FAILED
        and bool(unticked)
        and all(item.evidence.startswith(SKIPPED_HERE) for item in unticked)
    )


def draft_reason(
    outcome: AttemptOutcome,
    *,
    criteria: Mapping[str, str],
    failing_tests: list[str],
    changed: list[str],
    where: tuple[object, str, str],
) -> str:
    """The reason a draft is kept; a draft waiting on CI is remembered for the loop.

    The draft waits on CI only when its checks were the one failure, every
    criterion is checked by a named test, and no failing test lies in a file
    the change touched. ``where`` is the pull request, its head and the issue.
    """
    pr = where[0]
    if pr:
        WAITING.drop(str(pr))  # this attempt decides afresh whether the draft waits
        WAITING.release_handback(str(pr))  # and answered any red run handed back
    if pr and _mend_waits(outcome, where, failing_tests, changed):
        return ready_on_ci.WAITING_ON_CI
    if not outcome.checks_failed and not _skipped_here_only(outcome):
        return _unproven_reason(outcome, criteria, changed, where)
    named = _named_tests(outcome, criteria)
    waits = bool(pr) and _only_ci_can_judge(named, failing_tests, changed)
    if waits or _kept_for_retry(outcome, pr, changed):
        _remember(where, named, failing_tests)
    return ready_on_ci.WAITING_ON_CI if waits else CHECKS_FAILED


def _unproven_reason(
    outcome: AttemptOutcome, criteria: Mapping[str, str], changed: list[str], where: tuple[object, str, str]
) -> str:
    """``criteria unproven`` for a failed outcome whose local checks passed or were skipped (issue #4675).

    Only an unproven criterion made it fail, so it was never a failed delivery:
    the draft waits on CI and names the criteria no test proved.
    """
    if outcome.kind != OUTCOME_FAILED:
        return outcome.kind
    pr, head, external_id = where
    if pr and not any(path.startswith(ready_on_ci.WORKFLOW_PREFIX) for path in changed):
        named = _named_tests(outcome, criteria)
        WAITING.add(
            ready_on_ci.WaitingDraft(
                pr=str(pr),
                head=head,
                criteria={key: str(test or "no named test") for key, test in named.items()},
                closing_line=issue_line.last_lines(external_id.rsplit("-", 1)[-1]),
                unproven=tuple(key for key, test in named.items() if not test),
            )
        )
    return ready_on_ci.CRITERIA_UNPROVEN


#: What proves a red-main criterion that names no test, such as "the checks on main are green".
_EVERY_CHECK = "every CI check"


def _mend_waits(
    outcome: AttemptOutcome, where: tuple[object, str, str], failing_tests: list[str], changed: list[str]
) -> bool:
    """Whether a red-main mend's draft waits on CI, and is remembered so (issue #4656).

    The issue the main watch files names its tests in criteria, not in a
    report, so its draft never qualified and sat green for half an hour on
    26.12. CI running the test that turned main red is the evidence.
    """
    mends = mend_ready.mended_tests([item.text for item in outcome.evidence])
    if not mends or any(path.startswith(ready_on_ci.WORKFLOW_PREFIX) for path in changed):
        return False
    pr, head, external_id = where
    criteria = {str(item.n): mend_ready.mended_test(item.text) or _EVERY_CHECK for item in outcome.evidence}
    WAITING.add(
        ready_on_ci.WaitingDraft(
            pr=str(pr),
            head=head,
            criteria=criteria,
            closing_line=issue_line.last_lines(external_id.rsplit("-", 1)[-1]),
            local_failures=tuple(failing_tests),
            mends=mends,
        )
    )
    return True


def _named_tests(outcome: AttemptOutcome, criteria: Mapping[str, str]) -> dict[str, str | None]:
    """Each criterion's number with the test that proves it, or None when it has no proof."""
    return {str(item.n): criteria.get(str(item.n)) if _proven(item) else None for item in outcome.evidence}


def _only_ci_can_judge(named: Mapping[str, str | None], failing_tests: list[str], changed: list[str]) -> bool:
    """Whether every criterion is proven and no failing test lies in a file the change touched."""
    reason = ready_on_ci.waiting_reason(criteria=named, local_run_passed=False, changed_files=tuple(changed))
    touched = set(changed)
    return reason is not None and all(_test_path(name) not in touched for name in failing_tests)


def _remember(
    where: tuple[object, str, str], named: Mapping[str, str | None], failing_tests: list[str]
) -> None:
    """Keep the draft at ``where`` in the register, so the loop's round asks CI about its head."""
    pr, head, external_id = where
    WAITING.add(
        ready_on_ci.WaitingDraft(
            pr=str(pr),
            head=head,
            criteria={key: str(test or "named in the report") for key, test in named.items()},
            closing_line=issue_line.last_lines(external_id.rsplit("-", 1)[-1]),
            local_failures=tuple(failing_tests),
        )
    )


def _kept_for_retry(outcome: AttemptOutcome, pr: object, changed: list[str]) -> bool:
    """A failed draft kept open for the retry also waits for CI's judgement (issue #1401).

    On 17 December such drafts sat green on CI for an hour because only the
    local run, slowed by the machine's load, had failed. CI is the evidence
    the project trusts; a change to CI's own workflow still never qualifies.
    """
    if not pr or outcome.kind != OUTCOME_FAILED:
        return False
    return not any(path.startswith(ready_on_ci.WORKFLOW_PREFIX) for path in changed)


def look_round(
    gateway: object,
    emit: Callable[[str, dict[str, object]], None],
    register: WaitingDrafts = WAITING,
) -> dict[str, str]:
    """One round's look at every waiting draft; only a draft still waiting is kept.

    Each look writes :data:`LOOK_EVENT` with the pull request and its head
    first, so the supervisor sees the step running (issue #1272).
    """
    drafts = register.all()
    for draft in drafts:
        emit(LOOK_EVENT, {"pr": draft.pr, "head": draft.head})

    by_pr = {draft.pr: draft for draft in drafts}

    def _emit(name: str, payload: dict[str, object]) -> None:
        if name == ready_on_ci.MOVED_EVENT:  # the next round asks about the new head (issue #2925)
            register.move(str(payload["pr"]), old=str(payload["from"]), new=str(payload["head"]))
        if name == RED_EVENT:  # the retry is told which CI checks failed (issue #1322)
            pr = str(payload.get("pr"))
            failing = payload.get("failing")
            reasons = payload.get("reasons")
            register.keep_red(
                pr,
                [str(n) for n in failing] if isinstance(failing, list) else [],
                reasons if isinstance(reasons, dict) else None,
            )
            red = by_pr.get(pr)  # the red run goes back to the engine (issue #1485)
            for issue in closed_by_body(red.closing_line if red else ""):
                register.hold_for_handback(issue, pr)
        emit(name, payload)

    outcomes = ready_on_ci.look_all(gateway, drafts, _emit)
    for pr, outcome in outcomes.items():
        _settle(pr, outcome, by_pr[pr], register, emit)
    return outcomes


#: How long each red-main mend's draft has sat green; one watch for the loop's process (issue #4656).
STUCK = mend_ready.StuckMends()


def _settle(
    pr: str,
    outcome: str,
    draft: ready_on_ci.WaitingDraft,
    register: WaitingDrafts,
    emit: Callable[[str, dict[str, object]], None],
) -> None:
    """Forget a judged draft; a mend still a draft on a green CI waits on and may be named stuck."""
    if outcome == ready_on_ci.GREEN_DRAFT:
        STUCK.green(pr, draft.mends, emit)
        return
    STUCK.forget(pr)
    if outcome != ready_on_ci.WAITING:
        register.drop(pr)


def skipping_waiting(
    select: Callable[..., BoardIssue | None],
    register: WaitingDrafts = WAITING,
) -> Callable[..., BoardIssue | None]:
    """The loop's selection with every issue whose draft waits on CI left out (issue #1322).

    On 17 December the loop picked issue #291 three times while its draft
    waited on CI; each attempt pushed a new head and restarted CI. The issue
    is pickable again once the round has judged the draft and forgotten it.
    """

    def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
        waiting = register.issues()
        on_skip = kwargs.get("on_skip")
        kept = []
        for issue in issues:
            if issue.external_id.rsplit("-", 1)[-1] in waiting:
                if callable(on_skip):
                    on_skip(issue, DRAFT_WAITS)
                continue
            kept.append(issue)
        return select(kept, **kwargs)

    return _select


def with_ready_on_ci(
    merge_pass: Callable[[], object] | None,
    gateway: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    register: WaitingDrafts = WAITING,
    sweep: Callable[[], object] | None = None,
) -> Callable[[], object]:
    """The loop's merge step with the ready-on-CI look run first, so a draft turned ready may merge.

    ``sweep`` runs before both, so a red pull request found on start is held
    for the CI hand-back before the merge pass names it (issue #1493).
    """

    def _step() -> object:
        if sweep is not None:
            sweep()
        if register.all():
            look_round(gateway(), emit, register)
        return None if merge_pass is None else merge_pass()

    return _step
