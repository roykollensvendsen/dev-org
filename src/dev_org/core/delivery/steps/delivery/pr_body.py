"""The pull request body of a delivery: writing it, checking it and mending it.

The runner opens a pull request for every delivery, and its body says what
happened (GIT-R12, GIT-R13, GIT-R16): the state, what it needs from the
operator, the engine's intent, the criteria with their evidence, the checks
that ran and the git details. This module holds that writing, the check that
runs the host project's own ``pr-body`` gate over it, and the rebuild from
dev-org's own record when the engine's words fail that gate. It is mixed into
``DeliveryRunner`` so the runner's file does not carry it.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from zoneinfo import ZoneInfo

from dev_org.core.delivery.checks.checks_handback import NARROWED
from dev_org.core.delivery.steps.delivery import late_checks
from dev_org.core.delivery.steps.delivery.closing_report import closing_part
from dev_org.core.delivery.steps.delivery.completion import (
    unwired_complete,
    unwired_refs_line,
    unwired_state_line,
)
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.file_drift import (
    drift_lines,
    issue_expected_files,
    untouched_named_line,
)
from dev_org.core.delivery.steps.delivery.open_issue_words import kept_open
from dev_org.core.delivery.steps.delivery.scope_mismatch import untouched_lines
from dev_org.core.delivery.steps.delivery.title_words import fits_intent, title_in_details
from dev_org.core.delivery.steps.delivery.tried import split_results, tried_block
from dev_org.core.delivery.steps.delivery.unwired import (
    file_unwired_followup,
    unimported_modules,
    unimported_sentences,
    wired_in_line,
)
from dev_org.core.observe.log.log import claimed_line
from dev_org.model.board import issue_line
from dev_org.model.board.lifecycle import OUTCOME_PARTIAL, OUTCOME_STOPPED, AttemptOutcome
from dev_org.model.results.red_runs import waits_for_main_lines
from dev_org.model.results.verdicts import ci_waiting_line
from dev_org.model.slices.slice_parser import TRY_HEADING, try_command

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
    from dev_org.foundation.state.models import Attempt, Task

#: The operator's zone, in which the body's written-when line reads a time
#: (GIT-R12): a time reads HH:MM and the zone, CET or CEST.
_OSLO_TZ = ZoneInfo("Europe/Oslo")


@dataclass(frozen=True)
class PrFacts:
    """The facts of one attempt that both the body and its mend are written from (issue #3159)."""

    external_id: str
    branch: str
    title: str
    verification: dict[str, object]
    verified_head: str
    outcome: AttemptOutcome
    issue_body: str = ""
    closing: str = ""  # the engine's last message, carried as its closing report (issue #3760)
    fix_proof: str = ""  # whether a fix's new tests fail without it; empty for no fix (issue #4482)
    usage: tuple[Mapping[str, object], ...] = ()  # the attempt's session.usage payloads (DEL-R43)
    criteria_note: str = ""  # the criteria changed or could not be compared since the start (BOARD-R42)


class PrBodyMixin:
    """Writing, checking and mending a pull request body, mixed into ``DeliveryRunner``."""

    #: The faults the last mend left, when they were only a path in the intent (issue #1426).
    _path_faults: tuple[str, ...] = ()

    #: The "Wire in" follow-up filed for this attempt, when its feature is not yet called (issue #1454).
    _wire_in: str | None = None

    #: The new source files nothing but tests imports, which make the status partial (issue #1738).
    _unwired_paths: tuple[str, ...] = ()

    #: The command the issue names to try the change, which the body must show run (issue #2855).
    _try_it: str = ""

    if TYPE_CHECKING:
        engine_budget_s: int
        engine_name: str
        model: str
        session_id: str
        _now: Callable[[], datetime]

        def _emit(self, record: dict[str, object]) -> None: ...
        def _active_dir(self) -> pathlib.Path: ...
        def _git(self, *args: str) -> str: ...
        def _changed_paths(self, branch: str) -> list[str]: ...

    def _unwired(
        self,
        external_id: str,
        title: str,
        report: EngineReport | None,
        outcome: AttemptOutcome,
        where: tuple[str, Mapping[str, object]] | None = None,
    ) -> str | None:
        """File the "Wire in" follow-up when the feature is not called (issues #1454, #1532).

        The report may say so, or the branch of ``where`` (the branch and the
        issue) may add a module under ``src/dev_org`` that no source module
        imports, unless the issue's expected files name it as an entry point.
        Writes ``delivery.unwired_followup`` and returns the follow-up's
        number, which turns the body's last line from ``Closes`` to ``Part of``.
        """
        found: tuple[str, ...] = ()
        self._unwired_paths = ()
        if where is not None and outcome.complete:
            branch, issue = where
            expected = issue_expected_files(str(issue.get("body") or ""))
            self._unwired_paths = unimported_modules(self._active_dir(), self._added_paths(branch), expected)
            found = unimported_sentences(self._unwired_paths)
        filed = file_unwired_followup(
            getattr(self, "gateway", None),
            external_id=external_id,
            title=title,
            report=(report, found),
            outcome=outcome,
        )
        if filed is None:
            return None
        self._emit(filed[1])
        return filed[0]

    def _added_paths(self, branch: str) -> list[str]:
        """The files the branch adds over main, or none when the range cannot be read (issue #1532)."""
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            out = self._git("diff", "--name-only", "--diff-filter=A", f"{base}...{branch}")
        except DeliveryError:
            return []
        return [line.strip() for line in out.splitlines() if line.strip()]

    def _check_pr_body(self, *, body: str) -> None:
        """Refuse ``body`` when the pr-body check finds a fault (GIT-R13)."""
        self._refuse_pr_body(faults=self._pr_body_faults(body))

    def _refuse_pr_body(self, *, faults: list[str]) -> None:
        """Refuse a pull request body that a fault would block (GIT-R13).

        Before any pull request opens, dev-org's own body runs through the
        same form check as CI's ``pr-body`` job (``scripts/check_pr_body.py``),
        so a body with a fault — a heading out of layout, a ``## Risk`` part
        the rules dropped, no ``Made by:`` line, a tool's signature — is never
        sent to GitHub. A fault prints one stderr line per problem and raises
        here, before anything opens; the trace already holds the same lines
        in ``pr_body.refused`` (issue #1278).
        """
        if not faults:
            return
        for line in faults:
            print(line, file=sys.stderr)  # noqa: T201
        detail = "the pull request body fails the pr-body check"
        raise DeliveryError(detail)

    def _emit_pr_body_refused(self, where: dict[str, str], *, faults: list[str], text: str) -> None:
        """Write one ``pr_body.refused`` to the trace, with every fault line (issue #1278).

        ``where`` names the task, attempt, issue and branch. ``text`` says
        whose words the check refused: ``engine`` for the body built on the
        engine's report, ``rebuilt`` for dev-org's own rebuild. Without it
        the fault lines reached only stderr, and nobody could tell which rule
        a refused body broke.
        """
        self._emit(
            {
                "event_type": "pr_body.refused",
                "task_id": where["task_id"],
                "attempt_id": where["attempt_id"],
                "external_id": where["external_id"],
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "issue": where["external_id"],
                    "branch": where["branch"],
                    "text": text,
                    "faults": list(faults),
                },
            }
        )

    def _mended_pr_body(self, body: str, facts: PrFacts, *, task: Task, attempt: Attempt) -> str:
        """A pull request body built from dev-org's own record alone (issue #943).

        The engine's own words are what a script cannot vouch for, so a body
        the pr-body check refused is rebuilt without them: the issue title,
        the commits and the checks. A body that passes is returned as it
        is; a rebuilt body that still fails opens as a draft with the faults
        listed under its details, so the work is never lost (issue #2263).
        """
        self._path_faults = ()
        self._try_it = try_command(facts.issue_body)
        faults = self._pr_body_faults(body)
        if not faults:
            return body
        external_id, branch = facts.external_id, facts.branch
        where = {"task_id": task.id, "attempt_id": attempt.id, "external_id": external_id, "branch": branch}
        self._emit_pr_body_refused(where, faults=faults, text="engine")
        self._emit(
            {
                "event_type": "pr_body.rebuilt",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {"branch": branch, "reason": "the engine's words failed the pr-body check"},
            }
        )
        rebuilt = self._pr_body(facts, report=None, budget_s=self.engine_budget_s)
        faults = self._pr_body_faults(rebuilt)
        if faults:
            self._emit_pr_body_refused(where, faults=faults, text="rebuilt")
        if faults:
            # dev-org's own text still fails: the work is kept as a draft with
            # the faults listed, never left on a branch (issues #1426, #2263).
            self._path_faults = tuple(faults)
            return _with_faults(rebuilt, faults)
        return rebuilt

    def _opens_as_draft(self, *, draft: bool) -> bool:
        """Whether the PR opens as a draft: as decided, or for faults the mend left (issue #2263)."""
        return draft or bool(self._path_faults)

    def _pr_body_faults(self, body: str) -> list[str]:
        """The pr-body check's fault lines for ``body``; empty when it passes."""
        checkout = self._active_dir()
        script = checkout / "scripts" / "check_pr_body.py"
        if not script.exists():
            # The gate can only run where the host project carries it; without
            # the script there is nothing to run, so nothing is refused.
            return []
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as handle:
            handle.write(body)
            file = handle.name
        try:
            done = subprocess.run(  # noqa: S603 - the host's own pr-body gate with our own body
                [sys.executable, str(script), "--file", file],
                cwd=checkout,
                # Only the command to try is passed on: the issue's decisions are the reviewer's to check.
                env={**os.environ, "ISSUE_BODY": f"{TRY_HEADING}\n\n```\n{self._try_it}\n```\n"},
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        finally:
            with suppress(OSError):
                pathlib.Path(file).unlink()
        if done.returncode == 0:
            return []
        lines = [line for line in done.stdout.splitlines() + done.stderr.splitlines() if line.strip()]
        return lines or ["the pr-body check refused the body"]

    def _pr_title(self, branch: str, *, fallback: str) -> str:
        """The pull request title: the subject of the oldest change commit.

        The title is the subject of the oldest ``feat`` or ``fix`` commit on
        the branch, or else of the oldest commit, dev-org's own GIT-R8 commit
        included (GIT-R11). It is worked out again at every push, so a later
        attempt that adds an older-seeming fix never rewrites it. It never
        says who made the change, how it ended, or which issue it serves: no
        maker's mark, no ``(partial)`` note. A branch whose subjects cannot
        be read falls back to the issue's title (``fallback``), never to an
        invented phrase.
        """
        subjects = self._commit_subjects(branch)  # newest first
        oldest_first = list(reversed(subjects))
        for subject in oldest_first:
            if subject.startswith(("feat:", "fix:")):
                return subject
        return oldest_first[0] if oldest_first else fallback

    def _pr_body(self, facts: PrFacts, *, report: EngineReport | None, budget_s: int) -> str:
        """The pull request body says what happened, honestly (GIT-R12/R13/R16).

        The body opens with the three lines of GIT-R12 -- the state, what it
        needs from the operator, and when it was written -- because a phone
        shows the top first and each reads aloud as it stands. Then the parts
        follow in the order of GIT-R13 under exactly those headings: Intent
        and What changed and the reviewer's points are the engine's words
        from its report, the criteria are the issue's words with dev-org's
        one evidence line under each, How it was checked is dev-org's own
        record of the local checks, and The details names the git facts and
        who made it. The status line, the ticked boxes and the last line all
        come from the one ``outcome`` record (GIT-R15), so they cannot
        disagree.

        A complete delivery's body always ends with ``Closes #<issue>``,
        appended last and unconditionally, so a template or a long title can
        never drop it and a merged PR always closes the issue it delivered
        (issue #244). Any other delivery is a draft: it ends with
        ``Part of #<issue>`` (after a line saying the issue stays open) and deliberately carries no
        ``Closes`` line, so merging it never closes the issue it did not
        finish (GIT-R16).
        """
        external_id, branch, title, outcome = facts.external_id, facts.branch, facts.title, facts.outcome
        verification, verified_head, issue_body = facts.verification, facts.verified_head, facts.issue_body
        number = issue_line.bare_number(external_id)
        ran_any = bool(verification.get("ran_any"))
        checks_passed = _checks_passed(verification)
        # RULE: a self-delivered PR body opens with its status line
        unwired = unwired_complete(outcome, self._unwired_paths)  # issue #1738
        parts = [
            unwired_state_line(self._unwired_paths) if unwired else _state_line(outcome),
            _needs_line(outcome, number),
            _written_line(self._now(), checks_passed=checks_passed, checks_ran=ran_any),
            "",
        ]
        parts.extend(self._intent_part(report=report, title=title))
        parts.extend(self._changed_part(report=report, touched=self._changed_paths(branch)))
        parts.extend(closing_part(facts.closing))  # the engine's measured result (issue #3760)
        parts.extend(self._criteria_part(outcome, facts.criteria_note))
        parts.extend(self._reviewer_part(report=report, outcome=outcome, external_id=external_id))
        parts.extend(["## How it was checked", _checked_text(verification, verified_head)])
        parts.extend([facts.fix_proof, ""] if facts.fix_proof else [""])
        details = self._details_part(
            number=number, branch=branch, verified_head=verified_head, budget_s=budget_s
        )
        made_by = next(n for n, line in enumerate(details) if line.startswith("- Made by:"))
        details.insert(made_by, used_line(facts.usage))  # what the engine claimed it used (DEL-R43)
        # The details end on a blank line; the files the change and the issue's
        # expected list disagree on are named just before it (issue #668).
        details[-1:-1] = drift_lines(issue_expected_files(issue_body), self._changed_paths(branch))
        details[-1:-1] = self._untouched_lines(report, branch)  # GIT-R34, issue #6136
        details[-1:-1] = title_in_details(title, report)  # kept out of the intent (issue #2263)
        parts.extend(details)
        if unwired:
            # New code nothing calls never closes its issue (issue #1738).
            ending = unwired_refs_line(number=number, unwired=self._unwired_paths)
        elif outcome.complete and self._wire_in:
            # A feature not yet called keeps its issue open until the follow-up merges (issue #1454).
            ending = wired_in_line(number=number, followup=self._wire_in)
        elif outcome.complete:
            # RULE: a self-delivered PR body always ends with its Closes line
            ending = issue_line.last_lines(number)
        else:
            ending = issue_line.last_lines(number, issue_line.NOT_FINISHED)
        text = "\n".join(parts)
        if not ending.startswith("Closes"):
            # Words above a Part of line never close the issue either (issue #6254).
            text = kept_open(text)
        return f"{text}\n{ending}".rstrip()

    def _untouched_lines(self, report: EngineReport | None, branch: str) -> list[str]:
        """The details lines for the repository paths What changed names but the branch left alone."""
        if report is None or not report.changed:
            return []
        root = self._active_dir()
        return untouched_lines(
            report.changed, self._changed_paths(branch), lambda path: (root / path).exists()
        )

    def _intent_part(self, *, report: EngineReport | None, title: str) -> list[str]:
        """The ``## Intent`` part: the engine's report words, or the title.

        The engine's own intent from its report is the only source; with no
        report the issue's title is the fallback, so the part is never empty
        (GIT-R13).
        """
        intent = [_plain_intent(line) for line in report.intent] if report is not None else []
        if not intent:
            intent = [_intent_fallback(title)]
        return ["## Intent", *intent, ""]

    def _changed_part(self, *, report: EngineReport | None, touched: list[str]) -> list[str]:
        """The ``## What changed`` part: the report's sentences, or a fallback line.

        When the engine's sentences name a file the change did not touch, one
        fixed line under them says so (issue #668). It only informs the
        reader: the delivery's outcome is decided elsewhere and never by it.
        """
        changed = list(report.changed) if report is not None else []
        if changed:
            flag = untouched_named_line(changed, touched)
            return ["## What changed", *changed, *([flag] if flag else []), ""]
        return [
            "## What changed",
            "The engine left no report. The commits are listed under the details.",
            "",
        ]

    def _criteria_part(self, outcome: AttemptOutcome, note: str = "") -> list[str]:
        """The ``## Acceptance criteria`` part: each criterion with its evidence line.

        ``note`` opens the part when the issue's criteria changed after the attempt started,
        or could not be compared (BOARD-R42).
        """
        opening = ["## Acceptance criteria", *([note] if note else [])]
        if not outcome.evidence:
            return [*opening, "The issue names no acceptance criteria.", ""]
        parts = [*opening, ""]
        for item in outcome.evidence:
            box = "x" if item.ticked else " "
            parts.append(f"- [{box}] {item.n}. {_whole_sentence(_unnumbered(item.text))}")
            parts.append(f"      {item.evidence}")
        waiting = ci_waiting_line([(item.n, item.evidence) for item in outcome.evidence])
        parts.extend(["", waiting] if waiting else [])
        parts.append("")
        return parts

    def _reviewer_part(
        self, *, report: EngineReport | None, outcome: AttemptOutcome, external_id: str
    ) -> list[str]:
        """The reviewer's part, or ``## What happens next`` when the delivery is partial."""
        if outcome.complete:
            weak = list(report.weak_points) if report is not None else []
            if weak:
                return ["## What a reviewer should push on", "", *[f"- {point}" for point in weak], ""]
            return ["## What a reviewer should push on", "The engine named no weak point.", ""]
        return [issue_line.NEXT_HEADING, "", issue_line.next_steps(outcome, external_id), ""]

    def _details_part(self, *, number: str, branch: str, verified_head: str, budget_s: int) -> list[str]:
        """The ``## The details`` part: git facts and who made each change (GIT-R13)."""
        subjects = self._commit_subjects(branch)
        paths = self._changed_paths(branch)
        return [
            "## The details, for whoever maintains this",
            "",
            f"- Issue #{number}; branch {branch}, head {verified_head}.",
            f"- Commits: {', '.join(subjects) if subjects else 'none read'}.",
            f"- Files: {', '.join(paths) if paths else 'none read'}.",
            f"- Delivery budget: {budget_s}s.",
            f"- Made by: {_maker(self.engine_name, self.model)}, session {self.session_id}.",
            "- Intent, What changed and the reviewer's points are the engine's words.",
            "- The criteria are the issue's words. The rest is dev-org's own record.",
            "",
        ]

    def _commit_subjects(self, branch: str) -> list[str]:
        """The PR's own new commit subjects, newest first.

        The list must hold only the commits this PR adds over its merge-base
        with main — never history that later merged to main under the branch
        (issue #232). The rebase targets origin/main (issue #168/#173), and a
        stale local ``main`` would still contain the pre-rebase base, so the
        already-merged commits would leak into "What changed". The same base
        the rebase used therefore defines the range: origin/main when a remote
        exists, else main (the pattern the adapter's commit baseline uses,
        issue #188).
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            log = self._git("log", f"{base}..{branch}", "--format=%s").strip()
            return [line.strip() for line in log.splitlines() if line.strip()]
        except DeliveryError:
            return []  # a test worktree may not resolve the range; stay honest


def used_line(usage: tuple[Mapping[str, object], ...]) -> str:
    """The details' ``Used`` line: the engine time, tokens and money the engine's records claim (DEL-R43).

    The words are those ``dev-org show`` prints, ``unknown`` where no record
    named a figure; nothing is estimated from the settings' prices. The failed
    requests the engine retried are counted last, when there were any (DEL-R55).
    """
    return f"- Used: {claimed_line(usage)}."


def _with_faults(body: str, faults: list[str]) -> str:
    """``body`` with the check's faults listed in its details, before their closing blank line."""
    marker = "\n- Made by: "
    head, _, tail = body.partition(marker)
    if not tail:
        return body
    note = "\n- The pr-body check still refuses this text, so it opens as a draft: "
    listed = "".join(note + fault for fault in faults)
    made_by, _, rest = tail.partition("\n")
    return f"{head}{marker}{made_by}{listed}\n{rest}"


def _maker(engine: str, model: str) -> str:
    """The engine and its model for ``Made by:``, leaving out a model nobody knows (issue #1445)."""
    known = model.strip() and model.strip().lower() != "unknown"
    return f"{engine}, {model.strip()}" if known else engine


def _unnumbered(text: str) -> str:
    """A criterion's words without the issue's own leading number, which dev-org writes itself.

    An issue often numbers its criteria ("1. Foo"), and dev-org numbers each
    one again, so the body showed "1. 1. Foo" (issue #1445).
    """
    return re.sub(r"^\s*\d+[.)]\s+", "", text)


def _whole_sentence(text: str) -> str:
    """A criterion's words ending as a sentence, so its evidence line below is no broken line.

    The pr-body check refuses a line that ends inside a sentence while the
    paragraph goes on, and the evidence line follows every criterion. An
    issue's criterion often has no full stop, so dev-org's own body,
    rebuilt included, was refused for it (issue #1278).
    """
    text = text.rstrip()
    return text if text.rstrip(")\"'*_`]")[-1:] in ".!?:" else f"{text}."


def _state_line(outcome: AttemptOutcome) -> str:
    """The first of the three opening lines: the state (GIT-R12).

    A complete status counts the criteria it checked, with ``<m>`` equal to
    ``<n>``; a partial one counts ``Checked`` and ``Claimed`` together, with
    ``(claimed)`` when one is claimed. The line ends with a full stop and
    reads aloud as it stands. It is derived from the same ``outcome`` record
    as the ticks and the last line, so it cannot disagree with them
    (GIT-R15).
    """
    if outcome.complete:
        checked = sum(1 for item in outcome.evidence if item.ticked)
        total = len(outcome.evidence)
        if total:
            return f"Status: complete. {checked} of {total} criteria met, all checked. Local checks passed."
        return "Status: complete. Local checks passed."
    if outcome.kind == OUTCOME_PARTIAL:
        return _partial_state_line(outcome)
    if outcome.kind == OUTCOME_STOPPED:
        return "Status: stopped."
    if outcome.checks_failed:
        return "Status: checks failed."
    return "Status: criteria not checked."


def _partial_state_line(outcome: AttemptOutcome) -> str:
    """The state line of a partial delivery: out of time, with its count."""
    met = sum(1 for item in outcome.evidence if item.ticked or item.evidence.startswith("Claimed:"))
    total = len(outcome.evidence)
    if total:
        claimed = any(item.evidence.startswith("Claimed:") for item in outcome.evidence)
        note = " (claimed)" if claimed else ", all checked"
        return f"Status: partial. Out of time; {met} of {total} criteria met{note}."
    return "Status: partial. Out of time; criteria met: unknown."


#: Shapes the pr-body gate refuses in the intent, with the plain words put in
#: their place: rule and example numbers, issue numbers, and code marks.
_INTENT_JARGON = (
    (re.compile(r"\s*\((?:rule |see )?(?:OD-[A-Z]+-\d+|[A-Z]{2,}-[RE]\d+)\)"), ""),
    (re.compile(r"\b(?:OD-[A-Z]+-\d+|[A-Z]{2,}-[RE]\d+)\b"), "the delivery rules"),
    (re.compile(r"\s*\((?:issue |see )?#\d+\)"), ""),
    (re.compile(r"(?<![\w&])#\d+\b"), "an earlier issue"),
    (re.compile(r"`"), ""),
)


def _plain_intent(line: str) -> str:
    """The engine's intent line without the jargon the pr-body gate refuses.

    The intent is for a reader who has never seen the project, so the gate
    refuses rule numbers, issue numbers and code marks there. An engine that
    copies them from the issue (on 14.12 #729 wrote "DEL-R59" four times)
    had every delivery refused on its words alone. They are taken out here;
    the details below the intent keep every number.
    """
    for pattern, plain in _INTENT_JARGON:
        line = pattern.sub(plain, line)
    return line


def _needs_line(outcome: AttemptOutcome, number: str) -> str:
    """The second opening line: what the body needs from the operator.

    When it asks for something, the line ends with the exact command that
    answers it, so a reader knows what to do from the line alone (GIT-R12).
    The line ends with a full stop: the opening lines form one paragraph, and
    the pr-body gate refuses a line that ends inside a sentence. Without it
    every out-of-time draft was refused by dev-org's own gate (14.12).
    """
    if outcome.complete:
        return "Needs you: nothing. dev-org merges this when the checks here are green."
    if outcome.kind == OUTCOME_PARTIAL and outcome.all_checked:
        return f"Needs you: one more run. Every criterion is checked; then: dev-org deliver {number}."
    if outcome.kind == OUTCOME_PARTIAL:
        return f"Needs you: a split. Read the proposal on #{number}, then: dev-org approve {number}."
    if outcome.kind == OUTCOME_STOPPED:
        return f"Needs you: stopped. Fix it, then: dev-org deliver {number}."
    return "Needs you: nothing. The checks here failed; the change is not ready."


def _written_line(now: datetime, *, checks_passed: bool, checks_ran: bool) -> str:
    """The third opening line: when the body was written (GIT-R12).

    The line gives the day and the minute in the operator's zone, and what
    had happened by then, so a stale body says its own age. A push writes
    ``before the checks here ran`` (the checks on the pull request's page),
    and their result writes the line again; only local checks that failed
    say so instead. Passed local checks are already on the status line.
    """
    local = now.astimezone(_OSLO_TZ)
    zone = "CEST" if local.dst() else "CET"
    day = f"{local.day} {local.strftime('%b')}"
    minute = local.strftime("%H:%M")
    failed_here = checks_ran and not checks_passed
    when = "after the local checks failed" if failed_here else "before the checks here ran"
    return f"Written by dev-org on {day} at {minute} {zone}, {when}."


def _intent_fallback(title: str) -> str:
    """The Intent part when the engine left no report (GIT-R13).

    The issue's title stands in the engine's place, cut with ``…`` so the
    line fits a phone, and the part says plainly that the engine left no
    report rather than inventing an intent.
    """
    if not fits_intent(title):
        # A path or code in the title would fail dev-org's own check (issue #2263).
        return "The engine left no report. The issue's title is quoted under the details."
    limit = 74  # the title length that still fits the 80-column line, leaving room for the sentence
    shown = title if len(title) <= limit else f"{title[: limit - 1]}…"
    return f'The engine left no report. The issue says: "{shown}".'


def _checks_passed(verification: dict[str, object]) -> bool:
    """Whether the local checks that ran all passed (GIT-R13)."""
    raw = verification.get("results")
    return (
        bool(raw)
        and isinstance(raw, list)
        and all(isinstance(item, dict) and item.get("passed") for item in raw)
    )


def _checked_text(verification: dict[str, object], verified_head: str) -> str:
    """The ``How it was checked`` part: dev-org's own record, never the engine's word.

    Each documented command that ran is listed with its result; a project
    with no documented checks is reported as such -- dev-org invents no
    local pass (GIT-R13). The budget each check ran under is named alongside
    the results, so a check that comes near (or outruns) its bound reads as a
    number rather than a silent near-miss (t-GH-633). The measured time of the
    run is written next to the bound, so a reader sees how much of the budget
    the check actually took (t-GH-837).
    """
    raw = verification.get("results")
    results = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    items, tried = split_results(results)
    shown = [line for item in tried for line in tried_block(item, verified_head)]
    if not items:
        return "\n".join(["Local checks: not run.", *shown])
    lines = [_check_line(item, verified_head) for item in items]
    lines.extend(_tail_block(late_checks.first_run(items)))  # a late lint's lines (issue #5147)
    lines.extend(shown)
    budget = verification.get("budget_s")
    if budget:
        lines.append(_bound_line(budget, _last_elapsed(items)))
    lines.extend(narrowed_lines(verification) + waits_for_main_lines(verification))
    lines.extend(late_checks.unchecked_lines(verification, verified_head))  # issue #5121
    return "\n".join(lines)


def narrowed_lines(verification: dict[str, object]) -> list[str]:
    """A note that the re-run after a hand-back ran only the failing tests (issue #3246)."""
    narrowed = verification.get(NARROWED)
    if not narrowed or not isinstance(narrowed, list):
        return []
    line = (
        f"- The re-run after the hand-back covered only the {len(narrowed)} test(s) that had failed, "
        "not the whole suite; CI's full run here decides."
    )
    return [line]


def _elapsed(item: dict[str, object]) -> int | None:
    """The measured seconds of one check, when it carries a usable number."""
    elapsed = item.get("elapsed_s")
    if isinstance(elapsed, int) and elapsed >= 0:
        return elapsed
    return None


def _last_elapsed(items: list[dict[str, object]]) -> int | None:
    """The measured seconds of the last check that carries one."""
    measured = [seconds for item in items if (seconds := _elapsed(item)) is not None]
    return measured[-1] if measured else None


def _check_line(item: dict[str, object], verified_head: str) -> str:
    """One documented command that ran, with its result and measured time."""
    if late_checks.is_skipped(item):  # a late delivery's skipped check never reads as passed (#3265)
        return late_checks.skipped_line(item, verified_head)
    command = str(item.get("command") or "")
    status = "passed" if item.get("passed") else "FAILED"
    elapsed = _elapsed(item)
    timing = f" ({elapsed}s)" if elapsed is not None else ""
    return f"- Local checks at {verified_head[:7]}: `{command}`: {status}{timing}."


def _tail_block(first: object) -> list[str]:
    """The first check's own output as a code block, or nothing."""
    tail_raw = first.get("tail") if isinstance(first, dict) else None
    if not isinstance(tail_raw, list) or not tail_raw:
        return []
    # The checks' own output goes in a code block: its lines end anywhere,
    # and as plain text they broke the body's own line rule, so a draft
    # whose checks failed was refused before it could open (14 December).
    return ["", "```text", *(f"{line!s}" for line in tail_raw), "```", ""]


def _bound_line(budget: object, elapsed_s: int | None) -> str:
    """The budget the checks ran under, with the measured time of the run."""
    measured = f" This run measured {elapsed_s}s." if elapsed_s is not None else ""
    return f"Verification bound: {budget}s (derived from the suite's measured duration).{measured}"


#: How the third opening line starts: it says when the body was written, so it is never the record.
_WRITTEN_PREFIX = "Written by dev-org on "


@runtime_checkable
class PrBodyWriter(Protocol):
    """What rewriting a pull request's body needs from the gateway (GIT-R17)."""

    def pr_head(self, *, pr: str) -> Mapping[str, object]:
        """The pull request's state, with its ``body``."""
        ...

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the body of pull request ``pr`` with ``body``."""
        ...


def same_record(old: str, new: str) -> bool:
    """Whether two bodies say the same thing once the written-when line is left out (GIT-R17)."""

    def record(body: str) -> list[str]:
        return [line for line in body.strip().splitlines() if not line.startswith(_WRITTEN_PREFIX)]

    return record(old) == record(new)


def with_need_line(body: str, need: str) -> str:
    """``body`` with its second line, what it needs from the operator (GIT-R12), read as ``need``."""
    first, rest = body.split("\n", 1) if "\n" in body else (body, "")
    if not rest:
        return body
    _old, sep, after = rest.partition("\n")
    return f"{first}\n{need}{sep}{after}"


def rewrite_body(gateway: object, *, pr: str, body: str) -> bool:
    """Write ``body`` over pull request ``pr`` unless its record is unchanged; True when written.

    GIT-R17 asks for the body again at every push and whenever line 2
    changes. A record that says the same leaves the body, and any edit a
    person made, alone. A body that cannot be read is written anyway; a
    refused edit writes nothing and never stops the caller.
    """
    if not pr or not isinstance(gateway, PrBodyWriter):
        return False
    if same_record(_read_body(gateway, pr) or "", body):
        return False
    try:
        gateway.edit_pr_body(pr=pr, body=body)
    except OSError, RuntimeError, ValueError:
        return False
    return True


def _read_body(gateway: PrBodyWriter, pr: str) -> str | None:
    """The body of pull request ``pr``, or None when the gateway cannot read it."""
    try:
        return str(gateway.pr_head(pr=pr).get("body") or "")
    except OSError, RuntimeError, ValueError:
        return None


def rewrite_need(gateway: object, *, pr: str, need: str) -> bool:
    """Rewrite line 2 of pull request ``pr`` to ``need`` with no push (GIT-R17); True when written."""
    if not pr or not isinstance(gateway, PrBodyWriter):
        return False
    now = _read_body(gateway, pr)
    return bool(now) and rewrite_body(gateway, pr=pr, body=with_need_line(str(now), need))


__all__ = ["PrBodyMixin", "PrBodyWriter", "PrFacts", "rewrite_body", "rewrite_need", "same_record"]
