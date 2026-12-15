"""DeliveryRunner: one live delivery from a real issue to a real PR.

This is the "full delivery loop in practice" the pilot describes: read a
real issue from the board, run a qualified engine in a local working copy,
and open a real PR once the engine has produced a commit. It binds the real
pieces together — GitHubAdapter (board + Git), an engine adapter, and
GatewayService (mandate, ownership, journal, idempotency) — instead of the
deterministic doubles.

The engine adapter owns how its engine really works (section 4.1: engines
are interchangeable). ACP engines write files but do not commit; CLI/SDK
engines commit themselves. The adapter translates "deliver this issue"
into the engine's reality and returns the commit sha, so the core never
polls git or knows the engine's internals. The runner rebases its own
branch onto main before opening the PR, and refuses to open a PR with no
commit.
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from zoneinfo import ZoneInfo

from dev_org.agents.protocol import DeliveryPartialError, EngineError, ModelUnknownError
from dev_org.core import keep
from dev_org.core import processes as proc
from dev_org.core.comments import render_done_comment
from dev_org.core.labels import NEEDS_RETRY_LABEL as LABEL_NEEDS_RETRY
from dev_org.core.labels import NEEDS_SPLIT_LABEL as LABEL_NEEDS_SPLIT
from dev_org.core.labels import PARTIAL_LABEL as LABEL_PARTIAL
from dev_org.core.labels import READY_LABEL as LABEL_READY
from dev_org.core.lifecycle import (
    OUTCOME_FAILED,
    OUTCOME_PARTIAL,
    OUTCOME_STOPPED,
    AttemptOutcome,
    CriterionEvidence,
    attempt_outcome,
    criterion_evidence,
)
from dev_org.core.slice_parser import parse_slice
from dev_org.core.verdicts import CriterionVerdict, VerdictKind, tick_criteria_in_body
from dev_org.policy.engine import CREATE_PR, PolicyEngine, Rule
from dev_org.state import forms
from dev_org.state.models import Attempt, Task

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: The default durable root for per-delivery worktrees (ADR-DEV-020).
#: Outside /tmp and outside any repository checkout, so a delivery survives a
#: reboot and never collides with a shared workspace or another delivery's tree.
#: It is the delivery working-copy folder of DEL-R28, under the state folder
#: (``work_dir``), so an operator who backs up, moves or cleans dev-org's two
#: folders carries the working copies too — never the old ``~/.local/share``
#: third place (t-GH-698). Overridable through DEVORG_WORKTREES_ROOT so an
#: operator can choose the disk.


def default_worktrees_root() -> pathlib.Path:
    """The worktrees root to use when the caller does not supply one.

    Defaults to the delivery working-copy folder of DEL-R28,
    :func:`dev_org.state.forms.work_dir` (``~/.local/state/dev-org/work/``),
    which a generation of any version resolves to the same folder (GEN-R37).
    An operator who wants the working copies on a particular disk names a root
    outright with ``DEVORG_WORKTREES_ROOT``.
    """
    overridden = os.environ.get("DEVORG_WORKTREES_ROOT")
    return pathlib.Path(overridden) if overridden else forms.work_dir()


def default_workspace() -> pathlib.Path:
    """The shared delivery checkout to use when the caller does not supply one.

    The checkout is the base git repository every per-delivery worktree is
    created from (ADR-DEV-020). It lives as dev-org's own clone of the project
    under the repository-clones folder of DEL-R28 (:func:`dev_org.state.forms.repos_dir`,
    ``~/.local/state/dev-org/repos/dev-org``), never in ``/tmp``: on 14
    December 2026 a clean-up of ``/tmp`` removed the old checkout and every
    delivery after 10.10 ended four seconds after it started, before its
    engine, with the cause in nobody's log. A caller that manages its own
    checkout names it outright with ``--workspace`` (the ``start`` seams and
    the remote-node dispatch do); this is the default when it does not.
    """
    return forms.repos_dir() / "dev-org"


#: The marker a delivery attempt's scratch folder carries to say which process
#: owns it (t-GH-823). The loop's start-up clean-up reads it; a scratch folder
#: whose owner is gone is no longer live and may be removed (AC2).
SCRATCH_OWNER_FILE = ".owner"

#: How often the loop's disk gate considers an amount of free space too small
#: to start a delivery (t-GH-823 AC3): below this many bytes the loop pauses
#: with a reason instead of starting work.
SCRATCH_MIN_FREE_BYTES = 2 * 1024 * 1024 * 1024

#: The fraction of a mount that is "too full" for ``dev-org doctor`` to warn
#: on (t-GH-823 AC3): above 80 % the work folder's or /tmp's row reads a note.
SCRATCH_WARN_FRACTION = 0.8


def directory_usage(path: pathlib.Path) -> tuple[int, int]:
    """The total and free bytes on the mount that holds ``path``.

    ``shutil.disk_usage`` reports the whole mount the folder lies on, not the
    folder itself; ``forms.dir_size`` reports the folder alone. The doctor and
    the loop's disk gate both reason about the mount (free space before a
    delivery), so this returns the mount's two figures. A non-existent path
    yields zeros: ``/tmp`` and the work folder always exist on a real rig, and
    a test that points at a missing folder gets a clean ``(0, 0)``.
    """
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return (0, 0)
    return (usage.total, usage.free)


def scratch_warning(scratch_root: pathlib.Path | None = None) -> str | None:
    """A line naming which of the work folder or /tmp is over 80 % full, or None.

    The doctor's disk row and the loop's pause both read the same warning rule
    (t-GH-823 AC3): a mount more than 80 % full is a note an operator should
    see before more deliveries run, because the local checks write into the
    work folder and the engine needs room to start. None means neither is too
    full, so the row reads ok and the loop does not pause.
    """
    root = scratch_root if scratch_root is not None else forms.scratch_dir()
    mounts = (
        # the work folder's mount; the folder itself is the composition root's
        # setting, the default is the state folder's work/scratch (DEL-R28)
        ("work folder", root),
        ("/tmp", pathlib.Path("/tmp")),  # noqa: S108 - tmp is the mount compared here
    )
    full: list[str] = []
    for name, path in mounts:
        total, free = directory_usage(path)
        if total <= 0 or free < 0:
            continue
        used = total - free
        if used / total > SCRATCH_WARN_FRACTION:
            full.append(name)
    if not full:
        return None
    names = " and ".join(full)
    verb = "is" if len(full) == 1 else "are"
    return f"{names} {verb} more than {int(SCRATCH_WARN_FRACTION * 100)} % full"


def scratch_pause_reason(scratch_root: pathlib.Path | None = None) -> str | None:
    """Why the loop should not start a delivery, or None when it may.

    t-GH-823 AC3: a delivery must not start when the work folder's disk or
    /tmp has less than :data:`SCRATCH_MIN_FREE_BYTES` free, because the engine
    starts and the checks write there; the loop then pauses with this reason
    instead of starting a delivery. None means both mounts have room, so a
    delivery may start.
    """
    root = scratch_root if scratch_root is not None else forms.scratch_dir()
    mounts = (
        ("work folder", root),
        ("/tmp", pathlib.Path("/tmp")),  # noqa: S108 - tmp is the mount compared here
    )
    for name, path in mounts:
        total, free = directory_usage(path)
        # A folder not made yet reads (0, 0): that is no measure, not a full
        # disk, and it must never pause the loop for good.
        if total <= 0:
            continue
        if 0 <= free < SCRATCH_MIN_FREE_BYTES:
            gib = SCRATCH_MIN_FREE_BYTES / (1024 * 1024 * 1024)
            return f"{name} has less than {gib:g} GB free; pausing instead of starting a delivery"
    return None


def clean_scratch(scratch_root: pathlib.Path | None = None) -> int:
    """Remove scratch a dead attempt left; return the bytes freed.

    The loop runs this at start-up (t-GH-823 AC2): one subfolder per attempt
    keeps everything that attempt made, and when the attempt ends its own
    cleanup removes it. What is left at a loop start belongs to an attempt
    that is no longer running — its owner process is gone. Only a folder whose
    owner marker names a dead process is removed, so a live delivery's scratch
    is never touched; a folder with no marker, or whose owner is still alive,
    is left alone. The bytes freed are returned so the caller can say in the
    log how much it cleaned.
    """
    root = scratch_root if scratch_root is not None else forms.scratch_dir()
    if not root.is_dir():
        return 0
    freed = 0
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        marker = folder / SCRATCH_OWNER_FILE
        if not marker.is_file():
            continue  # not dev-org's own scratch shape; never delete it
        try:
            owner = int(marker.read_text(encoding="utf-8").strip())
        except OSError, ValueError:
            continue  # unreadable or malformed; never delete on a guess
        try:
            os.kill(owner, 0)
        except ProcessLookupError:
            pass  # the owner is gone; this scratch is dead
        except PermissionError:
            continue  # someone else's process; never delete
        else:
            continue  # the owner is still alive; this is a live attempt
        freed += forms.dir_size(folder)
        shutil.rmtree(folder, ignore_errors=True)
    return freed


def ensure_delivery_workspace(workspace: pathlib.Path, remote: str) -> bool:
    """Make ``workspace`` a usable clone of the shared delivery checkout.

    A delivery creates its per-issue worktrees from this checkout, so a
    checkout that is missing or broken ends the delivery before the engine
    starts (t-GH-848). This repairs both so a delivery goes on instead of
    dying: a missing folder is cloned from ``remote``, and a folder that
    exists but is not a git repository is moved aside (never deleted, so
    nothing is destroyed) and a fresh clone takes its place. Returns True
    when a clone was made, False when the existing checkout was already
    usable, so the caller can record what happened in the trace. Raises
    :class:`DeliveryError` when git is unavailable or the clone fails,
    naming the cause so the caller can journal it.
    """
    git = shutil.which("git")
    if git is None:
        message = "git is not installed; the shared delivery checkout cannot be cloned"
        raise DeliveryError(message)
    if workspace.exists():
        probe = subprocess.run(  # noqa: S603 - our own literal arguments
            [git, "-C", str(workspace), "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if probe.returncode == 0:
            return False  # an existing git checkout is a usable clone
        # Broken: present but not a git repository (the 11.12 worktrees whose
        # git link pointed into a lost checkout). Move it aside, never delete
        # it, then clone fresh in its place.
        aside = pathlib.Path(f"{workspace}.broken-{datetime.now(UTC):%Y%m%d-%H%M%S}")
        try:
            workspace.replace(aside)
        except OSError as error:
            message = f"the broken delivery checkout cannot be moved aside: {error}"
            raise DeliveryError(message) from None
    workspace.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(  # noqa: S603 - our own literal arguments
        [git, "clone", remote, str(workspace)],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    if done.returncode != 0:
        message = f"the shared delivery checkout cannot be cloned from {remote}: {done.stderr.strip()[-200:]}"
        raise DeliveryError(message)
    return True


#: dev-org's own identity, the actor under which dev-org opens every pull
#: request it makes (GIT-R10). The GitHub App's bot account is the author on
#: the platform; this is the identity dev-org records and the title and body
#: never name a maker's mark on top of it.
DEV_ORG_ACTOR = "dev-org"

#: The operator's zone, in which the body's written-when line reads a time
#: (GIT-R12): a time reads HH:MM and the zone, CET or CEST.
_OSLO_TZ = ZoneInfo("Europe/Oslo")


#: How long the engine may work before the runner gives up. Measured
#: deliveries (2026-12-02/03): S issues commit in 0-6 min, M issues take
#: 14-25 min, and a cold engine session can idle for minutes before its
#: first progress. 15 min made every M delivery a draft (partial,
#: needs:split); 30 min covers the measured M range with headroom for a
#: slow session start, so a delivery finishes instead of timing out.
ENGINE_BUDGET_S = 30 * 60

#: The margin kept for the local checks beyond their last measured time when a
#: delivery withholds the checks' time from the engine (t-GH-931). Two minutes
#: covers the checks' warm-up and the delivery's own finish-up after the engine
#: stops, so the checks never start on a clock that is already spent.
CHECK_MARGIN_S = 2 * 60

#: The time kept for the local checks when no measured check time exists yet
#: (t-GH-931). Before the first delivery measures the suite, ten minutes is the
#: hold, so the engine cannot spend every minute of its budget and so strand
#: the very checks that decide the delivery.
CHECK_RESERVE_FALLBACK_S = 10 * 60

#: The trace event that records how long one delivery's local checks took
#: (t-GH-931); the newest one is the "last measured time" the next delivery keeps.
CHECKS_MEASURED_EVENT = "delivery.checks_measured"


def last_check_time_from(lines: Iterable[str]) -> int | None:
    """The newest measured check time among trace lines, or None when there is none.

    Lines that are not JSON, or not a ``delivery.checks_measured`` record with
    a whole, non-negative number of seconds, are skipped rather than trusted.
    """
    found: int | None = None
    for line in lines:
        if CHECKS_MEASURED_EVENT not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("event_type") != CHECKS_MEASURED_EVENT:
            continue
        payload = record.get("payload")
        seconds = payload.get("checks_time_s") if isinstance(payload, dict) else None
        if isinstance(seconds, int) and not isinstance(seconds, bool) and seconds >= 0:
            found = seconds
    return found


#: The GitHub identity every delivery commit and every merge carries
#: (GIT-R9, GIT-R21). dev-org is a GitHub App installation whose token
#: performs the push and the merge; the commits it creates must carry the
#: same identity, never whatever ``user.name``/``user.email`` the host
#: machine happens to have configured (an operator shell, for example).
DELIVERY_AUTHOR_NAME = "dev-org"
DELIVERY_AUTHOR_EMAIL = "dev-org@users.noreply.github.com"


def delivery_identity() -> tuple[str, str]:
    """The name and email every delivery commit is authored and committed by."""
    return (DELIVERY_AUTHOR_NAME, DELIVERY_AUTHOR_EMAIL)


# The draft PR labels stand in dev_org.core.labels (imported above as
# LABEL_PARTIAL and LABEL_NEEDS_SPLIT, the names callers already use):
# partial says the delivery is not complete, needs:split says the work
# ran out of time and the issue must be split.

#: How long one documented project check may run before the delivery gives up.
#: Derived from measurement, never hand-tuned: the host's own suite is the thing
#: verified here, so the bound must cover the suite's latest measured duration
#: or every deliverable that grows the suite fails verification (a stranding
#: mechanism). Measured 2026-12-10: the full local ``dev-org check`` took ~736 s
#: and two deliveries timed out at exactly 600 s (t-GH-404, t-GH-432), so the
#: old fixed 600 s bound was already below the suite it was meant to gate.
#: ``30 * 60`` (1800 s) covers that measurement with margin and gives the next
#: suites room to grow. Tests mirror this derivation: the constant must never
#: fall below the recorded baseline (see tests/test_delivery.py) and a check
#: that outgrows a stricter bound still passes (t-GH-633).
VERIFY_BUDGET_S = 30 * 60

#: The legacy bound this constant replaces, kept for the regression test that
#: proves a check outgrowing it now passes (t-GH-633). The 2026-12-10 23:00
#: watch timed two deliveries out at exactly this figure; the constant is the
#: documented record of what no longer holds, so the regression has a number to
#: beat instead of a magic literal.
_LEGACY_VERIFY_BOUND_S = 600

#: The state field value that closes an issue on the board (GIT-R24 step 1).
#: Provider-neutral: the adapter maps it to the board's own "closed" word.
ISSUE_CLOSED_STATE = "closed"

#: How many attempts the partial release makes against the gateway before it
#: reports ``delivery.partial_release_failed`` (t-GH-606). A draft PR makes the
#: issue unpickable until it is released, so a single transient gateway/network
#: slip must not strand it (the 2026-12-10 incident: a flaky ``gh`` JSON answer
#: logged a failed release and no partial tag, though the work was preserved on
#: the branch). The gateway adapter may itself retry a transient answer, so
#: these attempts are the core's own last line before it reports: each one calls
#: the ``release_partial_pr`` contract, and the adapter only closes the draft
#: after the work is preserved, so an exhausted retry leaves the draft open and
#: the head on its branch.
PARTIAL_RELEASE_ATTEMPTS = 3

#: How long the core sleeps between partial-release attempts (t-GH-606). A short
#: bounded pause lets a flaky network or API answer clear before the next try,
#: while the small bound keeps a persistent outage from holding the delivery
#: open for long: three attempts at one second each.
PARTIAL_RELEASE_BACKOFF_S = 1

#: How long an issue whose attempt ended by starting again from main is held
#: before the loop may pick it (t-GH-799 AC3). One hour: a re-pick sooner
#: would only repeat a branch that did not apply, while the hold releases the
#: moment something changed -- origin/main moved, or a person fixed the branch
#: -- which the held check reads off the repository itself. The night after
#: 13 December re-picked #347, #407 and #664 within minutes and burned up to
#: 30 minutes of engine each time on the same un-applying branch.
BRANCH_RETRY_HOLD_S = 60 * 60


@runtime_checkable
class DeliveryGateway(Protocol):
    """What the runner needs from the gateway: read an issue, open one PR."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read one issue's fields."""
        ...

    def open_pr(  # noqa: PLR0913 - the five delivery fields plus draft and labels
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool,
        labels: tuple[str, ...],
    ) -> str:
        """Open one PR, idempotently, and return its number.

        ``draft`` opens the PR as a draft (a partial delivery or a failed
        verification must not be merged as if complete); ``labels`` are the
        label names to apply to the PR.
        """
        ...


@runtime_checkable
class PrDraftGateway(Protocol):
    """What taking a pull request out of draft needs from the gateway.

    Separate from ``DeliveryGateway`` because opening a pull request and
    releasing its draft are different mandates (GIT-R20): a gateway that
    opens deliveries need not be able to release drafts. Only dev-org calls
    these, and only when its own record calls the delivery complete; a
    person clearing the draft on GitHub never reaches this contract.
    """

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft pull request out of draft."""
        ...

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove the named labels from a pull request in one step."""
        ...


@runtime_checkable
class PartialReleaseGateway(Protocol):
    """What releasing a partial delivery needs from the gateway (t-GH-488, BH3).

    A draft (partial) PR must not leave its own issue unpickable, so the
    delivery that made it preserves the work as a tag on origin, closes the
    draft, and removes the branch claim. This is a separate concern from
    opening a PR: a gateway that opens deliveries may lack it, and the runner
    degrades to leaving the partial for the merge gate to release later.
    """

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Preserve the PR's head as a tag, close the draft PR, return the tag name."""
        ...


@runtime_checkable
class IssueLabelRemovalGateway(Protocol):
    """What taking the retry mark off an issue needs from the gateway (t-GH-942).

    A retry that no longer keeps its draft open (it passed, or it ended in a
    terminal way) must clear ``needs:retry``, or the board would keep picking
    an issue whose open pull request is no longer waiting for a fix. A gateway
    without the step leaves the label for the operator, never failing the run.
    """

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off an issue, leaving its other labels alone."""
        ...


@runtime_checkable
class IssueLabelGateway(Protocol):
    """What marking an issue's own label needs from the gateway (t-GH-790).

    The PR state a partial delivery leaves and the issue that waits are
    different surfaces: the draft PR already carries ``needs:split``, but the
    issue itself must carry it too, so the loop never re-picks an issue whose
    split proposal waits for the owner (BOARD-R9, BOARD-R28). A gateway that
    opens deliveries may lack the step; the runner then degrades and the
    issue stays pickable, exactly as before.
    """

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue, leaving its other labels alone."""
        ...


@runtime_checkable
class PrFinalizeGateway(Protocol):
    """What closing a merged delivery's issue needs from the gateway (GIT-R24).

    Separate from ``DeliveryGateway`` and ``PrDraftGateway`` because finishing
    an issue is a different mandate from opening a delivery or releasing its
    draft: a gateway that opens deliveries need not be able to close them.
    Only dev-org calls these, and only after it has seen a delivery's pull
    request merge, so a merged issue is never left open to be delivered again
    (the 5.12 run: #434 stayed ``ready`` after its merge and would have been
    re-picked).
    """

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Close, relabel, or rewrite an issue's body in one gateway call."""
        ...


@runtime_checkable
class EngineAdapter(Protocol):
    """Run a delivery in a workspace and return the commit it produced.

    The adapter owns how its engine really works: an ACP engine writes
    files but does not commit, a CLI engine commits itself. The adapter
    translates "deliver this issue" into the engine's reality and returns
    the commit sha the delivery produced, so the core never needs to know
    the engine's internals (section 4.1: engines are interchangeable).
    """

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run the engine to completion in ``workspace``; return the commit sha."""
        ...

    def session_usage(self) -> object | None:
        """What the session reported it used, or None when it reported nothing.

        Optional: an engine that cannot report usage leaves it out, and the
        core records the session with the fields it does know (LOG-R24).
        """
        ...


@dataclass(frozen=True)
class ModelPrice:
    """The price per million input and output tokens for one model (LOG-R34).

    The price is a per-million-token rate in one currency, and ``source``
    names where the price came from, so a later price change never rewrites
    an old cost: the record keeps the price that held when its session ran.
    A part that was not known is ``None`` (unknown, never 0).
    """

    currency: str
    price_per_million_in: Decimal | None
    price_per_million_out: Decimal | None
    source: str


#: The one price catalogue the delivery knows today: the model dev-org runs
#: on and its peers, read from models.dev's engy sheet (the provider's own
#: published rates) on 2026-12-13. ``source`` is what each record keeps, so
#: a later re-read with new prices never rewrites an old cost (LOG-R34). A
#: model the catalogue does not name has no price, and its cost reads unknown.
_MODEL_PRICES: dict[str, ModelPrice] = {
    "engy/deepseek-v4-flash-0731": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.045"),
        price_per_million_out=Decimal("0.09"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
    "engy/deepseek-v4.1-flash": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.06"),
        price_per_million_out=Decimal("0.24"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
    "engy/deepseek-v4.1-flash-1017": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.06"),
        price_per_million_out=Decimal("0.24"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
}


def model_price(model: str | None) -> ModelPrice | None:
    """The price that holds for ``model`` in the built-in catalogue, or None.

    The model is matched on its whole ``provider/model`` id, so two providers
    serving the same underlying model can keep different prices. A model the
    catalogue does not name has no price the delivery can vouch for: its cost
    reads unknown, never 0 (LOG-R34).
    """
    if not model:
        return None
    return _MODEL_PRICES.get(model)


def provider_of(model: str | None) -> str | None:
    """The provider of a ``provider/model`` id (``engy/deepseek...`` -> ``engy``).

    A provider-less model is ``None``, so the usage record's provider reads
    unknown rather than an invented word (LOG-R6).
    """
    if not model or "/" not in model:
        return None
    return model.split("/", 1)[0]


@runtime_checkable
class MergedGateway(Protocol):
    """What finishing a merged PR needs from the gateway (GIT-R23 to R25).

    Separate from ``DeliveryGateway``: opening a pull request and closing
    out a merged one are different mandates. Only dev-org calls these, only
    on a pull request its own record opened, and only after the merge --
    the one ``pr.merged`` event and the one done-kind comment are written
    here, with the issue closed, the checked criteria ticked, the board
    moved and the branch cleaned up in the same ordered sequence.
    """

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue's fields (its body names the criteria to tick)."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the owned fields of one issue (here: its state and body)."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment (a merged PR is an issue on GitHub)."""
        ...

    def move_card(self, issue: str, column: str) -> None:
        """Move one issue's card to a board column."""
        ...

    def delete_remote_branch(self, branch: str) -> None:
        """Delete the merged branch on the remote (clean up, GIT-R25)."""
        ...


@runtime_checkable
class ReviewGateway(Protocol):
    """What amending the next attempt from a review needs from the gateway (GIT-R28).

    Separate from ``DeliveryGateway``: opening a pull request and reading the
    reviews its own PR carries are different mandates, so a gateway that opens
    deliveries need not read reviews. Only dev-org calls this, only on a pull
    request its own record opened -- the branch that names the issue -- and
    only to feed the operator's request-for-changes into the next attempt on
    that same branch.
    """

    def pull_request_reviews(self, *, branch: str) -> list[dict[str, object]]:
        """The reviews of the open pull request on a delivery branch, or empty.

        An issue with no open pull request (never opened, or already merged)
        returns empty: there is nothing a review could have asked for. Each
        review carries its author's login, its ``state`` and any ``body`` and
        ``line_comments`` the review made, so the caller can read what a
        changes-requested review asked the next attempt to fix.
        """
        ...


class DeliveryError(RuntimeError):
    """The delivery did not complete; the message says where it stopped.

    ``reason`` is the failure's code the loop reads off the exception
    (t-GH-752): a code in the loop's deterministic set parks the issue with a
    named ``loop.parked``, a transient code earns a retry, and ``None`` (the
    default) leaves the failure exactly as it was before. Only a delivery that
    wants the loop to tell one failure from another names it.
    """

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        """Bind the message and the optional reason code the loop may read."""
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class DeliveryRefusal:
    """A refused delivery's full diagnosis: the error, the why, and the next step.

    This is the plain-data contract a refused delivery carries (t-GH-615). The
    best-effort loop and its views used to report a refused delivery with only
    its short ``error`` (``loop.failed: no engine key is set``), while the
    actionable ``why`` (the missing provider line / file / cause) and ``next``
    (the exact command or edit) went to a log nobody reads by default. An
    operator must get the same one-glance answer the entry already formats, so
    the three fields travel together: ``error`` is the short line, ``why`` is
    the cause (the missing provider line/file, the unnamed model), and ``next``
    is the exact command or edit that fixes it. ``external_id`` names the issue
    refused (``GH-<n>``), empty when the refusal is not about one issue (an
    unreadable board).
    """

    error: str
    why: str
    next: str
    external_id: str = ""

    def to_dict(self) -> dict[str, str]:
        """The diagnosis as a JSON-ready object, for a trace event's payload."""
        return {"error": self.error, "why": self.why, "next": self.next}


class DeliveryRefusedError(DeliveryError):
    """The delivery was refused before it ran, carrying its full diagnosis.

    Raised by the delivery entry for a refusal an operator can act on (an
    unnamed model/provider, a missing or unreadable engine platform key, a
    missing project setting, an unreadable board). The caller decides what to
    do with the refusal (ADR-DEV-012): the loop journals the three fields on
    ``loop.failed``, a one-shot command prints them and returns code 1. The
    three fields travel as :class:`DeliveryRefusal`, so a refusal is never
    reduced to its short message on the way to the trace.
    """

    def __init__(self, error: str, why: str, next: str, external_id: str = "") -> None:  # noqa: A002 - the field is named ``next`` like the trace payload
        """Bind the short error, the cause, and the next step."""
        self.refusal = DeliveryRefusal(
            error=error,
            why=why,
            next=next,
            external_id=external_id,
        )
        super().__init__(error)


@dataclass(frozen=True)
class EngineReport:
    """The engine's report, read from ``.devorg/report.json`` (GIT-R27).

    The report is the engine's own words for the PR body: ``intent`` is what
    the change is for and where it stood, ``changed`` is what is different
    now (each string becomes one line of its part), ``weak_points`` are the
    weakest parts for the reviewer to push on, and ``criteria`` names one
    test per criterion of the issue (GIT-E18). Dev-org reads the file and
    removes it, so the report is never committed.
    """

    intent: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    weak_points: tuple[str, ...] = ()
    criteria: dict[str, str] = field(default_factory=dict)


def _string_lines(value: object) -> tuple[str, ...]:
    """The report's sentence lists as non-empty lines (GIT-E18).

    Each string becomes one line of its part; a value that is not a list of
    strings (or is missing) is no lines at all, so the part falls back.
    """
    if not isinstance(value, list):
        return ()
    return tuple(line for item in value if isinstance(item, str) if (line := item.strip()))


#: How long the reaping of a timed-out check may take once its group is
#: killed; only a process that left the group could still hold its pipes.
_REAP_GRACE_S = 30


def _kill_group(group: int) -> None:
    """Kill every process left in a check's process group; gone is fine."""
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError, PermissionError:
        return


def run_check(
    command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
) -> subprocess.CompletedProcess[str]:
    """Run one verification check in a process group of its own (#647).

    The check is the caller's own documented project gate, so it runs
    through the shell. It starts a new session (``start_new_session``), so
    it and everything it starts (a test server, the ``uv`` children of a
    ``uv run``) share one process group. When the check outruns ``timeout``
    the whole group is killed before :class:`subprocess.TimeoutExpired` is
    raised, and when it ends in time whatever it left running in the group is
    killed too: nothing a check started outlives the delivery. Killing only
    the shell, as ``subprocess.run`` does, left its children running and
    holding the pipes the delivery waits on.
    """
    with subprocess.Popen(  # noqa: S602 - the caller's own documented project gate
        command,
        shell=True,
        cwd=cwd,
        env=dict(env),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_group(process.pid)
            try:
                process.communicate(timeout=_REAP_GRACE_S)
            except subprocess.TimeoutExpired:
                process.kill()
            raise
        # The shell is gone; its group id stays reserved while anything it
        # left behind still runs, so this reaches exactly those leftovers.
        _kill_group(process.pid)
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


#: The ref-name prefix of the kept branches that preserve a delivery branch
#: whose work did not apply to main (t-GH-799). The prefix ``kept/`` can never
#: name a delivery branch of GIT-E8 (those start ``devorg/``), so a kept branch
#: is never pushed, deleted or guarded as if it were one of dev-org's own.
_KEPT_BRANCH_PREFIX = "kept/"


@dataclass(frozen=True)
class _KeptBranch:
    """One delivery branch's preserved work, kept when it did not apply to main.

    ``name`` is the ``kept/<branch>-<moment>`` ref a person reads to recover
    the work; ``created_at`` is the moment (epoch seconds) the delivery
    restarted from main, so the hour hold of t-GH-799 AC3 can judge age off
    the ref name alone, with no other bookkeeping.
    """

    name: str
    created_at: int


class DeliveryRunner:
    """Run one issue through a real engine to a real PR."""

    def __init__(  # noqa: PLR0913 - the six delivery bindings plus the worktree root, the event sink and the delivery identity
        self,
        *,
        workspace: pathlib.Path,
        gateway: DeliveryGateway,
        engine: EngineAdapter,
        engine_budget_s: int = ENGINE_BUDGET_S,
        verify_commands: tuple[str, ...] = (),
        verify_budget_s: int = VERIFY_BUDGET_S,
        last_check_time_s: int | None = None,
        worktrees_root: pathlib.Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        engine_name: str | None = None,
        model: str | None = None,
        phase: str = "work",
        price: ModelPrice | None = None,
        now: Callable[[], datetime] | None = None,
        operator_login: str | None = None,
        scratch_root: pathlib.Path | None = None,
    ) -> None:
        """Bind the runner to the workspace, gateway, and engine.

        ``workspace`` is the shared main working copy: the git repository from
        which per-delivery worktrees are created (ADR-DEV-020). When
        ``worktrees_root`` is None the runner keeps its legacy single-workspace
        mode (each checkout happens inside ``workspace`` itself); when a root
        is supplied, each delivery runs in its own git worktree at
        ``<worktrees_root>/<branch>`` on that branch, so two deliveries never
        share a checkout and an aborted run cannot block another issue.

        The engine is required: choosing which engine to run is the caller's
        job (an adapter-selection concern), never the core's. The core only
        knows the EngineAdapter contract (section 4.1).

        ``verify_commands`` are the host project's own documented checks
        (its AGENTS.md / CI gates), chosen by the caller, that the runner
        executes on the delivery branch before opening the PR. Their result
        is measured and reported in the PR body, so "verified" is a number,
        not a claim. ``verify_budget_s`` is how long one such check may run
        before the runner gives up on it; it derives from the suite's own
        measured duration (t-GH-633) and defaults to the documented
        ``VERIFY_BUDGET_S``, so a check that outgrows the suite's strictest
        bound still completes instead of being silently timed out.
        ``last_check_time_s`` is the local checks' last measured duration,
        supplied by the caller who has the measurements (t-GH-931); the runner
        withholds ``last_check_time_s`` plus a two-minute margin from the
        engine's working budget so the checks always have wall-clock time to
        run, and keeps the documented ten-minute fallback when no measurement
        has been taken yet. ``engine_name`` and
        ``model`` are the delivery's own record of the engine and the model
        (GIT-R7): dev-org writes them as trailers onto every delivery commit
        from its own record, never from the engine's say-so.

        ``phase`` is the LOG-R34 phase the session belongs to (``work``,
        ``fix``, ``review`` or ``unstick``); it is decided by the caller, who
        owns the issue's history, and named on the session's usage record so
        the phase is always recorded. ``price`` is the price per million input
        and output tokens that held for the model at that moment, with its
        source; when omitted the runner resolves the model's price from its own
        catalogue (:func:`model_price`), so a delivery still records the price
        that held without a caller supplying one.

        ``event_sink`` is an optional best-effort writer that receives one
        trace-shaped record per delivery event the runner itself journals
        (``attempt.preserved`` when an aborted delivery's work is stashed,
        ``attempt.reused`` when the next attempt applies that stash back), so
        preservation and reuse stay observable in the follow trace. The sink
        is best-effort: it, or its absence, never changes the delivery.

        ``now`` is the program's one time source for the body's written-when
        line (GIT-R12): a test injects a fixed clock so the written line is
        deterministic, and the default is the real clock.

        ``operator_login`` is the operator's GitHub login, the one review a
        request for changes is attributed to (GIT-R28). When it is set and the
        gateway can read reviews, a changes-requested review by that login on
        this delivery's own pull request amends the next attempt's mandate
        with the review's text and its line comments, so the engine answers
        the operator on the same branch. When absent (or the gateway cannot
        read reviews), a review never changes the mandate.
        """
        self.workspace = workspace
        self.worktrees_root = worktrees_root
        self.scratch_root = scratch_root if scratch_root is not None else forms.scratch_dir()
        self._active_worktree: pathlib.Path | None = None
        self.gateway = gateway
        self.engine = engine
        self.engine_name = engine_name or "unknown"
        self.model = model or "unknown"
        self.phase = phase
        self.price = price if price is not None else model_price(model)
        #: The delivery's own session identity (GIT-R7): the ``ses-`` form
        #: dev-org writes as the ``Session`` trailer on every delivery commit
        #: and in the PR body's ``Made by:`` line. Minted once per runner, so
        #: the whole delivery — every commit it carries — shares the one
        #: session that worked on it.
        self.session_id = f"ses-{uuid.uuid4().hex[:12]}"
        self.engine_budget_s = engine_budget_s
        self.verify_commands = verify_commands
        self.verify_budget_s = verify_budget_s
        #: The local checks' last measured duration (t-GH-931): None means no
        #: measurement has been taken yet, so the engine's reserve falls back to
        #: the documented ten minutes rather than a guessed check time.
        self.last_check_time_s = last_check_time_s
        self.event_sink = event_sink
        self._now = now if now is not None else lambda: datetime.now(UTC)
        self.operator_login = operator_login
        #: Whether the last rebase attempt actually rewrote the branch (t-GH-799):
        #: only a real rebase is a catch-up the trace records as ``attempt.caught_up``,
        #: so an already-up-to-date branch (or a first delivery) says nothing.
        self._last_rebase_happened = False
        #: Whether this delivery's catch-up had to move the branch onto origin/main
        #: because the earlier branch did not apply (t-GH-799 AC1). When true, a
        #: preserved stash of an aborted attempt is left for the person: the line
        #: of work that did not apply must not be carried onto main.
        self._started_fresh_after_conflict = False
        #: The step of the delivery this attempt has reached, so the one
        #: ``delivery.ended`` event every delivery writes names where it stopped
        #: (``started``, ``work``, ``pushed``, ``verified``, ``opened``). Updated at
        #: each checkpoint in the attempt; a delivery that fails leaves it at the
        #: last step it reached, never a claim it got further (t-GH-851).
        self._step = "started"
        #: The attempt's own ordinal for this issue (t-GH-851): how many times
        #: this issue's delivery has been attempted, so ``delivery.ended`` and the
        #: watch tell a retry from a new start. The caller names it when it knows
        #: the count (the loop); when it does not, the runner counts the prior
        #: preserved attempts it can see and defaults to one.
        self._attempt_number = 1
        #: Whether a draft this attempt opened was released (closed, work tagged)
        #: or was kept open (the gateway could not release, or the release failed),
        #: so ``delivery.ended`` says so in the same event (t-GH-851 AC1).
        self._draft_released = False
        self._draft_kept = False
        #: Whether this attempt continues a draft an earlier attempt kept open
        #: for a retry (the issue carried ``needs:retry`` when read, t-GH-942).
        self._continuing_draft = False

    def _emit(self, record: dict[str, object]) -> None:
        """Send one trace record to the event sink, best-effort.

        A delivery event (an abort preserved, a stash reapplied) is written
        only when a sink is configured; a missing or failing sink never
        changes the delivery, matching the trace's observability-only role.
        """
        if self.event_sink is None:
            return
        try:
            self.event_sink(record)
        except Exception:  # noqa: BLE001 - a trace write never fails the delivery
            return

    def _emit_delivery_ended(  # noqa: PLR0913 - the one event that names every ending fact (t-GH-851)
        self,
        external_id: str,
        *,
        reason: str,
        step: str,
        pr: object | None,
        attempt: Attempt,
        draft: bool = False,
        partial: bool = False,
    ) -> None:
        """Write the one ``delivery.ended`` event of an attempt, best-effort.

        Every way a delivery can end — a PR opened, a draft released or kept,
        a failure before any PR, a crash — reaches this once (t-GH-851). The
        event names the step it stopped at, the reason in plain words, the
        attempt's number and identity, the issue, and the pull request number
        or ``None`` when none was opened. A draft that this attempt closed
        (released, its work tagged) or kept open says so in the same event.
        Like every delivery event the write is best-effort: it never changes
        the delivery.
        """
        payload: dict[str, object] = {
            "issue": external_id,
            "attempt": self._attempt_number,
            "attempt_id": attempt.id,
            "step": step or self._step,
            "reason": reason,
            "pr": pr,
            "pr_opened": pr is not None,
            "draft": draft,
            "partial": partial,
        }
        if draft:
            payload["draft_released"] = bool(self._draft_released)
            payload["draft_kept"] = bool(self._draft_kept)
        self._emit(
            {
                "event_type": "delivery.ended",
                "task_id": attempt.task_id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": payload,
            }
        )

    def _count_prior_attempts(self, external_id: str, *, branch: str) -> int:
        """How many prior attempts this issue's delivery has made, or one.

        The attempt number ``delivery.ended`` and the loop read comes from
        the work an earlier attempt left behind: the ``kept/<base>-*``
        branches the conflict path keeps and the ``dev-org preserved`` stashes
        of aborted attempts (t-GH-852). When the runner cannot count them (a
        test double, a workspace not yet set up), the count defaults to one,
        so the event always carries a number.
        """
        base = branch.removeprefix("devorg/")
        count = 0
        try:
            kept = self._git("branch", "--list", f"kept/{base}-*").strip()
        except Exception:  # noqa: BLE001 - a count that fails is a count of one
            kept = ""
        for _line in kept.splitlines():
            if _line.strip():
                count += 1
        try:
            stash = self._git("stash", "list").strip()
        except Exception:  # noqa: BLE001 - a count that fails is a count of one
            stash = ""
        marker = f"dev-org preserved {external_id}"
        for line in stash.splitlines():
            if marker in line:
                count += 1
        return max(count + 1, 1)

    def _record_session_usage(self, *, task: Task, attempt: Attempt, external_id: str) -> None:
        """Journal one ``session.usage`` record for the session that just ended.

        One record per engine session (LOG-R24), carrying the tokens the
        engine reported for it (via its adapter), the phase it belongs to and
        the price per million input and output tokens that held for its model,
        with where the price came from (LOG-R34). A session whose engine
        reported nothing keeps those fields unknown, never 0. The record goes
        through the same best-effort sink as every runner event, so a logging
        failure never changes the delivery (A28).
        """
        usage = None
        report_usage = getattr(self.engine, "session_usage", None)
        if callable(report_usage):
            try:
                usage = report_usage()
            except Exception:  # noqa: BLE001 - a usage read never fails the delivery
                usage = None
        tokens_in = _usage_part(usage, "tokens_in")
        tokens_out = _usage_part(usage, "tokens_out")
        latency_ms = _usage_part(usage, "latency_ms")
        request_id = (
            str(usage.request_id) if usage is not None and isinstance(usage.request_id, str) else None
        )
        tokens_per_s = None
        if latency_ms is not None and latency_ms > 0 and tokens_in is not None and tokens_out is not None:
            seconds = Decimal(latency_ms) / 1000
            total = tokens_in + tokens_out
            tokens_per_s = int((Decimal(total) / seconds).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        price = self.price
        price_in = (
            str(price.price_per_million_in)
            if price is not None and price.price_per_million_in is not None
            else None
        )
        price_out = (
            str(price.price_per_million_out)
            if price is not None and price.price_per_million_out is not None
            else None
        )
        price_source: str | None = price.source if price is not None else None
        price_currency: str | None = price.currency if price is not None else None
        payload: dict[str, object] = {
            "model": self.model,
            "provider": provider_of(self.model),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_per_s": tokens_per_s,
            "latency_ms": latency_ms,
            "request_id": request_id,
            "phase": self.phase,
            "price_per_million_in": price_in,
            "price_per_million_out": price_out,
            "price_source": price_source,
            "price_currency": price_currency,
        }
        self._emit(
            {
                "event_type": "session.usage",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": self._now().isoformat(),
                "payload": payload,
            }
        )

    def _review_amendment(self, branch: str) -> str:
        """The operator's request-for-changes for this delivery's PR, or empty.

        GIT-R28: when the operator's login is configured, a changes-requested
        review by that login on the delivery's own open pull request (the one
        its branch names) amends the next attempt's mandate through
        :func:`review_mandate_amendment`, so the engine answers the operator
        on the same branch. A gateway that cannot read reviews, or no review,
        or a review by someone else, amends nothing.
        """
        if not self.operator_login:
            return ""
        if not isinstance(self.gateway, ReviewGateway):
            return ""
        try:
            reviews = self.gateway.pull_request_reviews(branch=branch)
        except Exception:  # noqa: BLE001 - a review that cannot be read never stops a delivery
            return ""
        return review_mandate_amendment(reviews, operator_login=self.operator_login)

    def _checks_reserve_s(self) -> int:
        """The time withheld from the engine so the local checks always run.

        t-GH-931: a delivery must end the engine's session before the checks'
        time is spent, or the engine can work right up to its own budget and
        leave the checks -- the very step that decides the delivery -- none.
        When a measured check time exists, the reserve is that time plus the
        two-minute margin; with none yet, the documented ten minutes are kept.
        """
        if self.last_check_time_s is not None and self.last_check_time_s >= 0:
            return self.last_check_time_s + CHECK_MARGIN_S
        return CHECK_RESERVE_FALLBACK_S

    def _engine_work_budget_s(self) -> int:
        """The engine's working budget: the delivery budget minus the checks' reserve.

        The engine may work only until its own budget leaves the checks that
        decide the delivery their measured time plus the margin (t-GH-931). At
        least one second is always kept so an engine gets a chance to commit
        anything at all, however mis-sized the numbers a caller supplied.
        """
        return max(1, self.engine_budget_s - self._checks_reserve_s())

    def _record_checks_time_reserve(self, *, task: Task, attempt: Attempt, external_id: str) -> None:
        """Journal the engine's working budget and why it is smaller than the delivery's.

        t-GH-931: the trace names both the checks' last measured time and the
        two-minute margin, so a reader sees that the engine stopped early to
        leave the checks their time rather than spending the whole delivery
        budget. The record is best-effort like every delivery event; it never
        changes the delivery. ``checks_time_s`` is None when nothing has been
        measured yet, and ``reserved_s`` then reads the ten-minute fallback.
        """
        self._emit(
            {
                "event_type": "delivery.checks_time_reserved",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "checks_time_s": self.last_check_time_s,
                    "margin_s": CHECK_MARGIN_S,
                    "reserved_s": self._checks_reserve_s(),
                    "engine_budget_s": self._engine_work_budget_s(),
                },
            }
        )

    def _record_checks_measured(
        self, *, task: Task, attempt: Attempt, external_id: str, verification: dict[str, object]
    ) -> None:
        """Journal how long the local checks took, so the next delivery can keep that time.

        t-GH-931: the next delivery's caller reads the newest of these records
        (``last_check_time_from``) and withholds that time plus the margin from
        the engine. Nothing is journaled when no check ran.
        """
        raw = verification.get("results")
        if not isinstance(raw, list):
            return
        elapsed = [
            item["elapsed_s"]
            for item in raw
            if isinstance(item, dict) and isinstance(item.get("elapsed_s"), int)
        ]
        if not elapsed:
            return
        self._emit(
            {
                "event_type": CHECKS_MEASURED_EVENT,
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {"checks_time_s": sum(elapsed)},
            }
        )

    # -- the delivery ------------------------------------------------------

    def deliver(
        self,
        *,
        external_id: str,
        attempt_id: str | None = None,
        attempt_number: int | None = None,
    ) -> dict[str, object]:
        """Deliver one issue: read it, run the engine, open the PR.

        Returns a summary: the task, the branch, the PR number, and the
        commit the engine made. Raises DeliveryError when the engine made
        no commit within the budget (nothing is opened then).

        Every way the delivery can end writes exactly one ``delivery.ended``
        event (t-GH-851): the step it stopped at, the reason in plain words,
        the attempt number, and the issue and the pull request number (or
        that none was opened). A draft this attempt closed or kept says so in
        that same event, so the watch and ``dev-org status`` tell a retry
        from a new start and a delivery that gave up from one that opened a
        PR.

        ``attempt_id`` is this run's own identity, distinct from the task id
        and from any earlier attempt of the same issue (issue #193). When the
        caller supplies one (the delivery entry records the same id in the
        session-start trace), every event the engine journals is attributed
        to that run and a later retry or restart cannot mix its history with
        this one. When omitted, the runner mints a fresh identity itself.

        ``attempt_number`` is the attempt's ordinal for this issue, so
        ``delivery.ended`` can tell a retry from a new start; when the caller
        omits it the runner counts the prior preserved attempts it can see
        and defaults to one.
        """
        if attempt_number is not None:
            self._attempt_number = attempt_number
        issue = self.gateway.read_issue(external_id)
        title = str(issue.get("title") or external_id)
        task = Task(
            id=f"t-{external_id}",
            organization_id="o-1",
            project_id="p-1",
            external_id=external_id,
            title=title,
            priority="P2",
        )
        attempt = Attempt(id=attempt_id or new_attempt_id(task.id), task_id=task.id)
        self._attempt = attempt
        self._issue_number = _issue_number(external_id)

        branch = self._branch_for(task, issue)
        self._continuing_draft = LABEL_NEEDS_RETRY in _string_lines(issue.get("labels"))
        # The unfinished-work guard runs inside _ensure_clean_workspace,
        # before any checkout or reset (issue #176). Any now-preserved work
        # of an earlier aborted attempt is reapplied into the fresh tree after
        # the guard, so the next attempt builds on it instead of starting from
        # origin/main (t-GH-459, the progress requirements).
        self._ensure_clean_workspace(branch, task=task, attempt=attempt, external_id=external_id)
        if self._continuing_draft and not self._started_fresh_after_conflict:
            # The trace says this attempt continues the kept draft on its own
            # branch, brought up to date with main, rather than starting anew.
            self._emit(
                {
                    "event_type": "attempt.continued_draft",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {"branch": branch, "head": self._git("rev-parse", "HEAD").strip()},
                }
            )
        # The attempt's ordinal, read after the workspace is ready so the count
        # of prior preserved work this issue left behind (kept branches and
        # stashes the runner can see) is accurate (t-GH-851).
        if attempt_number is None:
            self._attempt_number = self._count_prior_attempts(external_id, branch=branch)
        # The attempt runs below. When it ends without a completed PR and
        # leaves uncommitted work in its own worktree, the runner preserves
        # that work and removes the tree, so an aborted delivery never blocks
        # the night (t-GH-524). Leaving it would make the blockage script
        # count the dirty tree as an aborted delivery and stop the whole loop
        # until a person stashes and removes it by hand (the Dec 2026 nights,
        # GH-378/397/418/423 and friends). The cleanup runs only here, at the
        # moment this attempt itself exits, so a live in-flight delivery is
        # never touched: the tree is ours only because our own attempt just
        # ended in it. A partial delivery is not an abort — its work is
        # committed and carried as a draft PR, so no tree is removed. The
        # preserved work is stashed under a label naming the issue and the
        # interruption time (t-GH-459, DEL-R8), so a person or the next
        # attempt can tell one abort from another and can find it again.
        try:
            result = self._run_attempt(
                external_id=external_id,
                title=title,
                issue=issue,
                task=task,
                attempt=attempt,
                branch=branch,
                review_amendment=self._review_amendment(branch),
            )
        except DeliveryError as error:
            reason = str(error)
            tag_note = self._keep_partial_tag(branch=branch, external_id=external_id)
            note = self._preserve_aborted_worktree(
                branch=branch, task=task, attempt=attempt, external_id=external_id
            )
            self._emit_delivery_ended(external_id, reason=reason, step=self._step, pr=None, attempt=attempt)
            note = " ".join(part for part in (tag_note, note) if part)
            if note:
                message = f"{error} {note}"
                raise DeliveryError(message) from None
            raise
        except BaseException as error:  # noqa: BLE001 - any crash must still self-heal
            # A dropped engine connection is a delivery failure, never a loop
            # killer (t-GH-623): the engine channel closed mid-work or at
            # completion surfaces here (a ConnectionError is not an EngineError),
            # the abort's work is preserved and its tree removed just like any
            # crash, and the delivery is re-raised as a plain DeliveryError so
            # the loop journals ``loop.failed`` and leaves the issue on the board.
            reason = f"the delivery ended without a completed PR: {error}"
            self._keep_partial_tag(branch=branch, external_id=external_id)
            self._preserve_aborted_worktree(
                branch=branch, task=task, attempt=attempt, external_id=external_id
            )
            self._emit_delivery_ended(external_id, reason=reason, step=self._step, pr=None, attempt=attempt)
            raise DeliveryError(reason) from None
        # Every delivery that opened a pull request ends with one ``delivery.ended``
        # naming the PR, the draft state and the attempt (t-GH-851). The separate
        # ``pr.opened`` and draft events carry the same facts; this one is the single
        # ending line the watch reads.
        self._emit_delivery_ended(
            external_id,
            reason="opened a pull request" if not result.get("draft") else "opened a draft pull request",
            step="opened",
            pr=result.get("pr"),
            attempt=attempt,
            draft=bool(result.get("draft")),
            partial=bool(result.get("partial")),
        )
        return result

    def _run_attempt(  # noqa: PLR0913, PLR0915 - the attempt's five delivery fields plus the branch and the review amendment
        self,
        *,
        external_id: str,
        title: str,
        issue: dict[str, object],
        task: Task,
        attempt: Attempt,
        branch: str,
        review_amendment: str = "",
    ) -> dict[str, object]:
        """One attempt: run the engine, then rebase, verify, and open the PR.

        Extracted so ``deliver`` can wrap the whole attempt with its
        aborted-work self-heal: this method either returns the delivery
        summary (a PR was opened) or raises ``DeliveryError`` explaining where
        it stopped without completing the issue. It is the engine adapter that
        owns how its engine works (commit or not); the engine returns the
        commit sha the delivery produced. The core never polls git or knows
        the engine's internals. A partial delivery (budget reached, or a run
        that committed but left uncommitted work) is signalled with
        ``DeliveryPartial``: the work is committed and carried, but the
        delivery is not complete (issue #251). ``review_amendment`` is the
        operator's request-for-changes, already composed by ``deliver`` from
        the delivery's own pull request (GIT-R28); it is appended to the
        mandate so the engine answers the review on the same branch.
        """
        partial_reason = ""
        try:
            body = str(issue.get("body") or "")
            directive = self.architecture_directive()
            mandate = f"{body}{directive}"
            if review_amendment:
                mandate = f"{mandate}\n\n{review_amendment}"
            # The engine works only within a budget that leaves the local
            # checks their measured time plus a margin (t-GH-931), so a
            # session that ignores its own deadline still stops in time for
            # the checks that decide the delivery. The trace names both
            # numbers before the engine starts.
            engine_budget = self._engine_work_budget_s()
            self._record_checks_time_reserve(task=task, attempt=attempt, external_id=external_id)
            commit = self.engine.deliver_issue(
                task=task,
                attempt=attempt,
                mandate=mandate,
                budget=f"{engine_budget}s",
                workspace=str(self._active_dir()),
            )
        except DeliveryPartialError as partial:
            commit = partial.commit
            partial_reason = partial.reason
        except ModelUnknownError as error:
            # The one cause the operator can act on by naming another model:
            # it is reported as such, and the delivery ends here rather than
            # retrying with the engine's own default (DEL-R41).
            message = f"model unknown: {error}"
            raise DeliveryError(message) from None
        except EngineError as error:
            message = f"the engine could not deliver: {error}"
            raise DeliveryError(message) from None
        finally:
            # One ``session.usage`` record per engine session, however the
            # session ended (LOG-R24): what the engine reported it used, the
            # phase it belongs to (LOG-R34) and the price that held for its
            # model, with where that price came from. A session that failed
            # still spent tokens, so its record counts like any other; a
            # record with no tokens or no price keeps an unknown cost. The
            # write is best-effort and never changes the delivery.
            self._record_session_usage(task=task, attempt=attempt, external_id=external_id)
        # The engine's report (GIT-R27): dev-org reads its criteria map and
        # its own words for the PR body — the intent, what changed and the
        # reviewer's points come from here and nowhere else (GIT-R13) — then
        # removes the file so it is never committed.
        # The engine has produced a commit (or reached its budget); the delivery's
        # step is now the work phase until the branch is opened (t-GH-851).
        self._step = "work"
        report = self._read_engine_report()
        # Main may have moved while the engine worked; dev-org rebases its own
        # branch before opening the PR, so the delivery is never left BEHIND.
        # A conflict is documented, not force-resolved. After the rebase the
        # branch's head is the verified, published head: the engine's commit
        # may have been rewritten, so the PR records the actual head, not the
        # pre-rebase sha the engine reported (issue #168).
        self._rebase_onto_main(branch=branch)
        # GIT-R7/GIT-R3: dev-org writes the delivery trailers (Issue,
        # Attempt, Engine, Model, Session) from its own record onto every
        # delivery commit before the message check, then the whole
        # machine-checked message table runs over the branch. A fault refuses
        # the delivery with one line per fault and opens nothing, so the
        # engine (or the next attempt) reads the faults and rewrites, and
        # nothing is pushed.
        # A changelog hand edit the engine made is taken out before the trailers
        # are written and the message table runs, so the changelog check never
        # refuses dev-org's own pull request (t-GH-868 AC2), and the revert
        # commit carries the same delivery trailers as the rest of the branch.
        self._expunge_changelog_edits(branch)
        self._ensure_delivery_trailers(branch)
        # A message fault is mended, not fatal (issue #943): the engine gets
        # the faults back once and rewrites the messages; only a fault that
        # survives that one turn stops here.
        self._mend_delivery_messages(branch, task=task, attempt=attempt, budget=engine_budget)
        self._push(branch=branch)
        verified_head = self._head(branch=branch)
        verification = self._verify(branch=branch, external_id=external_id)
        self._record_checks_measured(
            task=task, attempt=attempt, external_id=external_id, verification=verification
        )
        # A partial delivery is always a draft: it must not look finished or
        # merge like one. A failed dev-org check also gives a draft (issue
        # #251): the work is not verified, so it must not be promoted as done.
        verify_failed = False
        raw_results = verification.get("results", [])
        if isinstance(raw_results, list):
            verify_failed = any(isinstance(raw, dict) and not raw.get("passed") for raw in raw_results)
        # The one record of how this attempt ended (GIT-R15): the evidence
        # lines are read from the engine's report and the checks' JUnit
        # results, and the draft flag, the labels, the ticks, the status
        # line and the last line are all derived from the outcome below, so
        # they cannot disagree. A criterion that is not Checked -- or a
        # failed check, or a budget expiry -- leaves a draft, never a
        # finished-looking pull request.
        evidence = self._criterion_evidence(issue, branch=branch, report=report, verification=verification)
        outcome = attempt_outcome(
            evidence=evidence,
            partial_reason=partial_reason,
            checks_failed=verify_failed,
        )
        draft = outcome.draft
        labels = list(outcome.labels)
        body = self._pr_body(
            external_id=external_id,
            branch=branch,
            title=title,
            report=report,
            verification=verification,
            verified_head=verified_head,
            outcome=outcome,
            budget_s=self.engine_budget_s,
        )
        # GIT-R13: dev-org's own body must pass the same form check as CI's
        # ``pr-body`` job before it is sent. A body with a fault (a missing or
        # misplaced heading, no Made by: line, a tool's signature, a Risk part
        # the rules dropped) is refused here, before any pull request opens, so
        # a faulty body is never sent to GitHub.
        body = self._mended_pr_body(
            body,
            external_id=external_id,
            branch=branch,
            title=title,
            verification=verification,
            verified_head=verified_head,
            outcome=outcome,
            task=task,
            attempt=attempt,
        )
        pr_number = self.gateway.open_pr(
            actor=DEV_ORG_ACTOR,
            task_id=task.id,
            branch=branch,
            title=self._pr_title(branch, fallback=title),
            body=body,
            draft=draft,
            labels=tuple(labels),
        )
        # The delivery's pull request is observable the moment it opens: one
        # ``pr.opened`` event names the branch and the PR number, so the follow
        # stream and the running view can tell the operator "pick -> work -> PR"
        # in one line instead of leaving a working-quiet delivery without a PR
        # looking the same as one that has none (2026-12-10 observation). The
        # record carries the attempt's own run identity and the branch, exactly
        # the facts a reader needs; best-effort like every delivery event.
        self._step = "opened"
        self._emit(
            {
                "event_type": "pr.opened",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "pr": pr_number,
                    "issue": external_id,
                    "branch": branch,
                    "attempt": self._attempt_number,
                    "draft": bool(draft),
                },
            }
        )
        # A draft is kept open when its own local checks failed: the committed
        # work can be fixed on its own branch, so the issue is re-picked and
        # the next attempt continues the same pull request (t-GH-942).
        # The draft must not leave the issue unpickable: it is
        # marked ``needs:retry`` so the board's selector ignores the open pull
        # request, and the loop picks it again to be brought up to date with
        # main. Every other draft is a terminal one (a budget expiry, a split
        # that waits) and is released: preserved as a tag on origin and closed,
        # so the issue becomes eligible and the next pick starts it afresh
        # (t-GH-488, BH3). The green-draft path (a complete, verified delivery)
        # is never released here; it leaves draft through its own promotion.
        # Best-effort: a gateway without the release operation, or a failed
        # release, logs the partial and still returns the delivery (the merge
        # gate holds the release as the backstop, so the issue still gets
        # released there).
        retained_for_retry = False
        if draft:
            if self._retain_failed_check_draft(
                external_id=external_id,
                outcome=outcome,
                task=task,
                attempt=attempt,
                branch=branch,
            ):
                retained_for_retry = True
            else:
                self._release_partial_if_capable(
                    external_id=external_id,
                    pr=pr_number,
                    branch=branch,
                    head_sha=verified_head,
                    task=task,
                    attempt=attempt,
                )
                if outcome.kind == OUTCOME_PARTIAL:
                    self._mark_waiting_for_split(
                        external_id=external_id,
                        task=task,
                        attempt=attempt,
                    )
        if self._continuing_draft and not retained_for_retry:
            self._clear_retry_mark(external_id=external_id, task=task, attempt=attempt)
        return {
            "task_id": task.id,
            "external_id": external_id,
            "branch": branch,
            "commit": commit,
            "verified_head": verified_head,
            "pr": pr_number,
            "partial": bool(partial_reason),
            "draft": bool(draft),
            "outcome": outcome.kind,
            "complete": outcome.complete,
            "retained_for_retry": retained_for_retry,
            "continued": self._continuing_draft,
            "checks_failed": bool(outcome.checks_failed),
        }

    def take_out_of_draft(self, *, pr: str, outcome: AttemptOutcome) -> bool:
        """Take dev-org's own pull request out of draft, when complete.

        Only dev-org's own record may do this, and only when that record
        calls the delivery complete (GIT-R20): the ``partial`` and
        ``needs:split`` labels come off in the same step, before the pull
        request is marked ready. A record that is not complete changes
        nothing -- in particular a person who cleared the draft on GitHub
        has not made the delivery complete, so this returns False and makes
        no gateway call at all.
        """
        if not outcome.may_take_out_of_draft:
            return False
        if not isinstance(self.gateway, PrDraftGateway):
            message = "the gateway cannot take a pull request out of draft"
            raise DeliveryError(message)
        self.gateway.remove_pr_labels(pr, (LABEL_PARTIAL, LABEL_NEEDS_SPLIT))
        self.gateway.mark_pr_ready(pr)
        return True

    def _release_partial_if_capable(  # noqa: PLR0913 - the release's five facts plus the run identity
        self,
        *,
        external_id: str,
        pr: str,
        branch: str,
        head_sha: str,
        task: Task,
        attempt: Attempt,
    ) -> str:
        """Preserve a partial delivery and close its draft when the gateway can.

        A draft PR makes ``has_open_pr`` true, so the issue is never re-picked
        until the draft is released (t-GH-488, BH3). When the gateway supports
        it, this tags the pushed head on origin, closes the draft, and removes
        the branch claim, then journals a ``delivery.partial_released`` event
        carrying the tag and the closure so the report can name them (BL5).
        Without the operation the partial is left for the merge gate, which is
        the release backstop; a failed release is reported, never silent.
        Returns the tag name, or "" when nothing was released.

        The release is retried a bounded number of times with a short backoff
        (t-GH-606): a single transient gateway or network slip must not strand
        the issue, so ``delivery.partial_release_failed`` is only reported once
        ``PARTIAL_RELEASE_ATTEMPTS`` attempts have all failed. The event then
        names the branch as the fallback retrieval point, because the
        ``release_partial_pr`` contract closes the draft only after the work is
        preserved -- by the tag, or by the branch that still holds the head -- so
        an exhausted retry leaves the draft open and the head reachable on its
        branch, the durable fallback the morning report can point at.
        """
        if not isinstance(self.gateway, PartialReleaseGateway):
            self._draft_kept = True
            self._emit(
                {
                    "event_type": "delivery.partial_not_released",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {"branch": branch, "pr": pr, "reason": "gateway cannot release"},
                }
            )
            return ""
        # The tag holds the work; the branch is the fallback that must never be
        # prematurely dropped. The attempt carries unchanged facts -- the branch
        # and the pushed head -- so the failure event can name the fallback.
        release = self.gateway.release_partial_pr
        tag = ""
        error_message = ""
        attempts = 0
        for _ in range(PARTIAL_RELEASE_ATTEMPTS):
            attempts += 1
            try:
                tag = str(release(pr=pr, branch=branch, head_sha=head_sha, issue=external_id) or "")
            except Exception as error:  # noqa: BLE001 - a failed release is recorded, the delivery still returned
                error_message = str(error)
                if attempts < PARTIAL_RELEASE_ATTEMPTS:
                    time.sleep(PARTIAL_RELEASE_BACKOFF_S)
                continue
            break
        if tag:
            self._draft_released = True
            self._emit(
                {
                    "event_type": "delivery.partial_released",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {
                        "branch": branch,
                        "pr": pr,
                        "issue": external_id,
                        "tag": tag,
                        "closure": "closed",
                    },
                }
            )
            return tag
        # The release never produced a tag, so the work is preserved only by the
        # branch: ``release_partial_pr`` closes the draft only after the work is
        # preserved, so an exhausted retry leaves the draft open and the head
        # commit reachable on origin under ``branch``. Name that branch as the
        # fallback retrieval point (t-GH-606): it is where a person -- or the
        # morning report -- finds the work without the tag.
        self._draft_kept = True
        self._emit(
            {
                "event_type": "delivery.partial_release_failed",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "branch": branch,
                    "pr": pr,
                    "error": error_message,
                    "attempts": attempts,
                    "head_sha": head_sha,
                    "fallback": {"kind": "branch", "ref": branch, "commit": head_sha},
                    "draft_closed": False,
                },
            }
        )
        return ""

    def _mark_waiting_for_split(self, *, external_id: str, task: Task, attempt: Attempt) -> None:
        """Mark a timed-out issue ``needs:split`` so the loop never re-picks it.

        A partial (timeout) delivery keeps ``ready`` on the issue and only the
        closed draft PR carries ``needs:split``, so without this the next fetch
        re-picks the issue and the half-done work runs out of time again
        (13 December: issue #754 was re-picked within thirteen minutes, and the
        second delivery ended in a second). Tagging the issue itself hands the
        selector its existing BOARD-R9 gate: an issue marked ``needs:split`` is
        never picked until ``dev-org approve`` carries the split out. The step
        is best-effort and anonymous (ADR-DEV-012): a gateway without the
        issue-label operation leaves the issue pickable, exactly as before, and
        a failed write is journaled, never a reason the delivery fails.
        """
        if not isinstance(self.gateway, IssueLabelGateway):
            return
        try:
            self.gateway.add_issue_label(external_id, LABEL_NEEDS_SPLIT)
        except Exception as error:  # noqa: BLE001 - a failed issue label must not fail the delivery
            self._emit(
                {
                    "event_type": "delivery.split_wait_mark_failed",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {"error": str(error)},
                }
            )
            return
        self._emit(
            {
                "event_type": "delivery.split_wait_marked",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {"label": LABEL_NEEDS_SPLIT},
            }
        )

    def _retain_failed_check_draft(
        self,
        *,
        external_id: str,
        outcome: AttemptOutcome,
        task: Task,
        attempt: Attempt,
        branch: str,
    ) -> bool:
        """Whether a draft that failed its checks is kept open for a retry.

        A failed local check (t-GH-942, AC1) does not mean the work must be
        thrown away: the draft's committed work can be fixed on its own branch,
        so it is kept open and the issue is re-picked to continue the same pull
        request, instead of being closed and rewritten from nothing.
        Only a draft that is not a failed-check outcome -- a budget expiry or a
        merely-unchecked criterion -- follows the terminal release path. A draft
        whose catch-up just restarted its branch from main (the earlier work
        conflicted and is kept as a kept branch) is also not retained here, because
        a fresh branch means a fresh pull request already.

        When the draft is retained, the issue is marked ``needs:retry`` so the
        selector ignores its open pull request and re-picks it, and the ending
        events report it kept, not released, so the trace says the delivery
        continued. Returns True when the draft is retained, False when it should
        follow the terminal release path. Best-effort and anonymous (ADR-DEV-012):
        a gateway without the issue-label operation leaves the issue to the merge
        gate's release backstop, and never makes the delivery fail.
        """
        if outcome.kind != OUTCOME_FAILED or not outcome.checks_failed:
            return False
        if self._started_fresh_after_conflict:
            # The branch could not be brought up to date with main; the conflict
            # path already kept its work and restarted the branch from main, so a
            # new pull request must start there.
            return False
        # The draft is kept open; the ending event reports it kept, not released.
        self._draft_kept = True
        self._mark_for_continuation(external_id=external_id, task=task, attempt=attempt)
        self._emit(
            {
                "event_type": "draft.kept_for_retry",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {"branch": branch, "attempt": self._attempt_number, "issue": external_id},
            }
        )
        return True

    def _mark_for_continuation(self, *, external_id: str, task: Task, attempt: Attempt) -> None:
        """Mark a retained issue ``needs:retry`` so the loop re-picks it.

        A retained failed-check draft stays open on its branch, so the board's
        ``has_open_pr`` is still true; without this label the loop would pass the
        issue over and the draft would freeze (t-GH-942).
        ``needs:retry`` tells the selector the open pull request is dev-org's own
        to continue, so the next pick reuses the same branch. Best-effort and
        anonymous (ADR-DEV-012): a gateway without the issue-label operation leaves
        the draft to the merge gate's release backstop.
        """
        if not isinstance(self.gateway, IssueLabelGateway):
            return
        try:
            self.gateway.add_issue_label(external_id, LABEL_NEEDS_RETRY)
        except Exception as error:  # noqa: BLE001 - a failed issue label must not fail the delivery
            self._emit(
                {
                    "event_type": "delivery.continue_mark_failed",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {"error": str(error)},
                }
            )

    def _clear_retry_mark(self, *, external_id: str, task: Task, attempt: Attempt) -> None:
        """Take ``needs:retry`` off an issue whose draft is no longer kept for a retry.

        Once a continued draft passes, or ends in a terminal way, the board must
        stop picking the issue past its open pull request (t-GH-942). Best-effort:
        a gateway without the step, or a failed call, is recorded, never fatal.
        """
        if not isinstance(self.gateway, IssueLabelRemovalGateway):
            return
        try:
            self.gateway.remove_issue_label(external_id, LABEL_NEEDS_RETRY)
        except Exception as error:  # noqa: BLE001 - a failed label removal must not fail the delivery
            self._emit(
                {
                    "event_type": "delivery.continue_clear_failed",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {"error": str(error)},
                }
            )

    def promote_if_green(self, *, pr: str, outcome: AttemptOutcome, checks_passed: bool) -> bool:
        """Take dev-org's draft PR out of draft when every check passes (GIT-R20).

        A delivery opened as a draft keeps its ``partial`` and ``needs:split``
        labels until two things hold together: the delivery record calls it
        complete *and* every check on the pull request has passed (the 5.12
        event's draft sat labelled partial with all checks green, and no one
        was left to release it). When both hold, the draft comes off and the
        labels come off in the same step, through :meth:`take_out_of_draft`;
        the merge itself is a separate decision (OD-GIT-2) and is not part of
        this step.
        """
        if not checks_passed:
            return False
        return self.take_out_of_draft(pr=pr, outcome=outcome)

    def finish_merged(  # noqa: PLR0913 - one explicit input per fact GIT-R17's record and comment name
        self,
        *,
        external_id: str,
        pr: str,
        branch: str,
        outcome: AttemptOutcome,
        merged_by: str = DELIVERY_AUTHOR_NAME,
        rule: str = "",
        approved_by: tuple[str, ...] = (),
        status_only: bool = False,
        emit: Callable[..., None] | None = None,
        merged_at: datetime | None = None,
    ) -> dict[str, object]:
        """Close out a PR that has merged, in GIT-R23 to R25's order.

        Called once dev-org's own record opened (GIT-R22) and the merge has
        happened. It writes the one ``pr.merged`` event and the one done-kind
        merged comment, each naming who merged, the rule and who approved
        (including ``status_only``), then closes the issue, ticks each
        checked criterion, moves the board and cleans the branch up. Only a
        record that calls the delivery complete may be finished; a record
        that is not complete -- or a branch a person opened -- changes
        nothing and raises.
        """
        if not outcome.complete:
            message = "a pull request is only finished when its record is complete"
            raise DeliveryError(message)
        if not str(branch).startswith("devorg"):
            message = "never finish a pull request dev-org's own record did not open"
            raise DeliveryError(message)
        if not isinstance(self.gateway, MergedGateway):
            message = "the gateway cannot finish a merged pull request"
            raise DeliveryError(message)
        when = merged_at or datetime.now(UTC)
        approved = _approval_names(approved_by, status_only=status_only)
        payload = pr_merged_event(
            pr=pr,
            merged_by=merged_by,
            rule=rule,
            approved_by=approved_by,
            status_only=status_only,
        )
        if emit is not None:
            emit("pr.merged", payload)
        verdicts = _verdicts_from_outcome(outcome)
        # Close the issue, tick the checked criteria, move the board, write
        # the one done-kind merged comment, then clean the branch up.
        self.gateway.update_issue(external_id, {"state": "closed"})
        body = str(self.gateway.read_issue(external_id).get("body") or "")
        ticked = tick_criteria_in_body(body, verdicts)
        if ticked != body:
            self.gateway.update_issue(external_id, {"body": ticked})
        self.gateway.move_card(external_id, "Done")
        summary = []
        if rule:
            summary.append(f"Merged by {merged_by} under the rule: {rule}.")
        summary.append(f"Approvals: {approved}." if approved else "Approvals: none.")
        comment = render_done_comment(pr=pr, merged_at=when, verdicts=verdicts, summary_lines=summary)
        self.gateway.add_issue_comment(external_id, comment)
        self._remove_worktree(branch)  # worktree gone (or already gone) after the merge
        self.gateway.delete_remote_branch(branch)
        return {
            "pr": pr,
            "external_id": external_id,
            "branch": branch,
            "outcome": outcome.kind,
            "merged_by": merged_by,
            "rule": rule,
            "approved_by": approved,
            "event": "pr.merged",
            "comment": "done",
            "cleaned_up": True,
        }

    def finalize_merged(self, *, external_id: str, pr: str, outcome: AttemptOutcome) -> dict[str, object]:
        """Finalize a delivery whose PR has merged (GIT-R24, GIT-R23, BOARD-R25).

        After the merge dev-org must not leave the issue standing ``ready``
        with its criteria unticked, or the loop delivers it again (the 5.12
        run: #434 stayed ready after its merge and would have been re-picked).
        This closes the issue when it is still open, drops the ``ready``
        label so it is never re-picked even while it lingers on the open
        board, and ticks each acceptance-criterion box the merged PR showed
        as checked, matched by its number. When the issue's criteria changed
        after dev-org wrote the body, nothing is ticked (GIT-R24 step 2); the
        issue is still closed. Returns what this step changed.
        """
        if not isinstance(self.gateway, PrFinalizeGateway):
            message = "the gateway cannot finalize a merged delivery"
            raise DeliveryError(message)
        issue = self.gateway.read_issue(external_id)
        changed: dict[str, object] = {"pr": pr, "closed": False, "dropped_ready": False, "ticked": 0}
        fields: dict[str, object] = {}
        if str(issue.get("state") or "OPEN").upper() != "CLOSED":
            fields["state"] = ISSUE_CLOSED_STATE
            changed["closed"] = True
        labels = _issue_labels(issue)
        if LABEL_READY in labels:
            fields["labels"] = tuple(label for label in labels if label != LABEL_READY)
            changed["dropped_ready"] = True
        body = str(issue.get("body") or "")
        if outcome.evidence and self._criteria_unchanged(body, outcome):
            ticked = tick_criteria_in_body(body, self._ticked_verdicts(outcome))
            if ticked != body:
                fields["body"] = ticked
                changed["ticked"] = sum(1 for item in outcome.evidence if item.ticked)
        if fields:
            self.gateway.update_issue(external_id, fields)
        return changed

    @staticmethod
    def _criteria_unchanged(body: str, outcome: AttemptOutcome) -> bool:
        """Whether the issue's criteria still read as the outcome judged them.

        GIT-R24 step 2 ticks nothing when the issue's criteria changed after
        the PR body was written, so the tick matched by number stays honest.
        """
        judged = [" ".join(item.text.split()) for item in outcome.evidence]
        current = [" ".join(criterion.text.split()) for criterion in parse_slice(body).criteria]
        return judged == current

    @staticmethod
    def _ticked_verdicts(outcome: AttemptOutcome) -> list[CriterionVerdict]:
        """The outcome's evidence as verdicts, so only checked boxes are ticked.

        The verdict module owns the tick rule (``Checked:`` only, BOARD-R25);
        the runner hands it the same evidence it rendered in the PR body, so
        the box ticked after the merge is the same criterion the body showed
        checked — never a box a person ticked in the issue.
        """
        return [
            CriterionVerdict(
                n=item.n,
                text=item.text,
                kind=VerdictKind.CHECKED if item.ticked else VerdictKind.NOT_MET,
                evidence=item.evidence,
            )
            for item in outcome.evidence
        ]

    # -- the mandate -------------------------------------------------------

    def architecture_directive(self) -> str:
        """The architecture procedure added to every delivery mandate.

        This is engine-agnostic and project-agnostic: whatever repository the
        engine works in, the host project's own conventions govern, and the
        core's architecture questions apply before a boundary-crossing
        change. It lives in the core because it is a delivery-quality rule,
        not an engine fact; the adapter adds engine-specific conventions
        (such as the ACP commit directive) on top.
        """
        return (
            "\n\nFollow this repository's own architecture conventions "
            "(AGENTS.md, CONTRIBUTING, decisions/) before designing. Before a "
            "change that crosses a module or layer boundary, ask: which part "
            "owns this decision, and does the core (or the project's center) "
            "know only the contract, never how a specific engine or adapter "
            "works? Do not create a new abstraction without at least two real "
            "users. If a choice would cost more to reverse than to take, write "
            "it down as a decision record in the project's decisions/ before "
            "building on it. Never edit the shared changelog file in a "
            "delivery: it converges on main by the operator's hand (GIT-R25)."
        )

    # -- git plumbing ------------------------------------------------------

    def _check_pr_body(self, *, body: str) -> None:
        """Refuse a pull request body that a fault would block (GIT-R13).

        Before any pull request opens, dev-org's own body runs through the
        same form check as CI's ``pr-body`` job (``scripts/check_pr_body.py``),
        so a body with a fault — a heading out of layout, a ``## Risk`` part
        the rules dropped, no ``Made by:`` line, a tool's signature — is never
        sent to GitHub. A fault prints one stderr line per problem and raises
        here, before anything opens.
        """
        faults = self._pr_body_faults(body)
        if not faults:
            return
        for line in faults:
            print(line, file=sys.stderr)  # noqa: T201
        detail = "the pull request body fails the pr-body check"
        raise DeliveryError(detail)

    def _mended_pr_body(  # noqa: PLR0913 - the body's evidence fields plus the run identity
        self,
        body: str,
        *,
        external_id: str,
        branch: str,
        title: str,
        verification: dict[str, object],
        verified_head: str,
        outcome: AttemptOutcome,
        task: Task,
        attempt: Attempt,
    ) -> str:
        """A pull request body built from dev-org's own record alone (issue #943).

        The engine's own words are what a script cannot vouch for, so a body
        the pr-body check refused is rebuilt without them: the issue title,
        the commits and the checks. A body that passes is returned as it
        is; a rebuilt body that still fails refuses the delivery.
        """
        if not self._pr_body_faults(body):
            return body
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
        rebuilt = self._pr_body(
            external_id=external_id,
            branch=branch,
            title=title,
            report=None,
            verification=verification,
            verified_head=verified_head,
            outcome=outcome,
            budget_s=self.engine_budget_s,
        )
        self._check_pr_body(body=rebuilt)
        return rebuilt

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

    def _read_engine_report(self) -> EngineReport | None:
        """The engine's report (GIT-R27), or None for no report.

        The engine leaves ``.devorg/report.json`` of the shape
        ``dev-org.engine-report.v1`` at the end of its turn: the intent and
        what changed as sentences, the weakest points for the reviewer, and
        one test per criterion. Dev-org reads it and removes it, so the
        report is never committed; a file that is missing, does not parse,
        or is not the ``dev-org.engine-report.v1`` shape is "no report". A
        report that parses but names no criteria is an ``EngineReport`` with
        an empty criteria map, which is different from no report: its
        criteria read ``Not met`` (GIT-R13).
        """
        note = self._active_dir() / ".devorg" / "report.json"
        try:
            raw = note.read_text(encoding="utf-8")
        except OSError:
            return None
        with suppress(OSError):
            note.unlink()  # best-effort; the read already happened
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("schema") != "dev-org.engine-report.v1":
            return None
        criteria_raw = data.get("criteria")
        if not isinstance(criteria_raw, dict):
            criteria_raw = {}
        criteria = {str(key): value for key, value in criteria_raw.items() if isinstance(value, str)}
        return EngineReport(
            intent=_string_lines(data.get("intent")),
            changed=_string_lines(data.get("changed")),
            weak_points=_string_lines(data.get("weak_points")),
            criteria=criteria,
        )

    def _read_junit_results(self) -> dict[str, str] | None:
        """Each test's result from the local checks' JUnit file, or None.

        The local checks write ``.devorg/junit.xml`` (GIT-R27); dev-org
        reads what each named test did there itself, never the engine's
        word. A missing or unreadable file, or one naming no tests, returns
        None -- the checks named no tests dev-org could read.
        """
        note = self._active_dir() / ".devorg" / "junit.xml"
        try:
            tree = ET.fromstring(note.read_text(encoding="utf-8"))  # noqa: S314 - the checks wrote this file
        except OSError, ET.ParseError:
            return None
        results: dict[str, str] = {}
        for case in tree.iter("testcase"):
            name = case.get("name") or ""
            if not name or results.get(name) == "failed":
                continue  # a failure already recorded stands
            if case.find("failure") is not None or case.find("error") is not None:
                results[name] = "failed"
            elif case.find("skipped") is None:
                results[name] = "passed"
        return results or None

    def _criterion_evidence(
        self,
        issue: dict[str, object],
        *,
        branch: str,
        report: EngineReport | None,
        verification: dict[str, object],
    ) -> tuple[CriterionEvidence, ...]:
        """One evidence line per criterion of the issue (GIT-R14).

        The criteria are the issue's words, read with the one BOARD-R4
        parser; an issue naming none has no evidence lines and its outcome
        rests on the checks alone, as before. Each named test's result is
        read from the checks' JUnit file, and whether the branch changed a
        line inside it from the branch's own diff.
        """
        criteria = parse_slice(str(issue.get("body") or "")).criteria
        if not criteria:
            return ()
        raw_results = verification.get("results", [])
        checks_passed = (
            bool(raw_results)
            and isinstance(raw_results, list)
            and all(isinstance(raw, dict) and raw.get("passed") for raw in raw_results)
        )
        junit = self._read_junit_results()
        evidence: list[CriterionEvidence] = []
        for criterion in criteria:
            named = (report.criteria if report is not None else {}).get(str(criterion.n)) or None
            result: str | None = None
            changed = False
            if named is not None:
                if junit is not None:
                    result = junit.get(named.rsplit("::", 1)[-1])
                changed = self._test_changed_on_branch(branch, named)
            evidence.append(
                criterion_evidence(
                    criterion.n,
                    criterion.text,
                    report_present=report is not None,
                    named_test=named,
                    junit_present=junit is not None,
                    test_result=result,
                    test_changed=changed,
                    local_checks_passed=checks_passed,
                )
            )
        return tuple(evidence)

    def _test_changed_on_branch(self, branch: str, nodeid: str) -> bool:
        """Whether the branch's diff adds or changes a line inside the test.

        ``nodeid`` is the report's ``<path>::<test>``. A test that only
        stands unchanged on the branch proves nothing about this delivery,
        so only a diff hunk landing inside the test function's lines counts
        (GIT-R27).
        """
        path, sep, test_ref = nodeid.partition("::")
        test_name = test_ref.rsplit("::", 1)[-1].strip() if sep else ""
        if not path or not test_name:
            return False
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            diff = self._git("diff", "--unified=0", f"{base}...{branch}", "--", path)
        except DeliveryError:
            return False
        test_range = _test_line_range(self._active_dir() / path, test_name)
        if test_range is None:
            return False
        start, end = test_range
        return any(
            not (range_end < start or range_start > end) for range_start, range_end in _added_ranges(diff)
        )

    def _ensure_clean_workspace(
        self,
        branch: str,
        *,
        task: Task | None = None,
        attempt: Attempt | None = None,
        external_id: str | None = None,
    ) -> None:
        """Prepare the working tree a delivery runs in for ``branch``.

        When the runner has a ``worktrees_root`` (ADR-DEV-020) it ensures a
        dedicated git worktree ``<worktrees_root>/<branch>`` exists on that
        branch and routes this delivery's git and engine operations into it.
        Otherwise it keeps the legacy single-workspace mode and checks the
        shared ``workspace`` out onto the branch.

        Either way the delivery base is the exact ``origin/main`` revision
        that will be rebased onto (issue #173): a stale local main would let
        the engine build against old code and then conflict on rebase. The
        unfinished-work guard runs *before* any checkout or reset, so a
        tracked edit on an existing delivery branch is never erased (issue
        #176): aborted work is reported, not silently discarded. A new
        branch is created directly from the fetched ``origin/main`` rather
        than by resetting local main, which would destroy uncommitted
        changes.

        An issue whose earlier attempt ended by starting again from main is
        held for an hour (t-GH-799 AC3): the hold runs before the worktree
        is created, so a re-pick within the hour refuses without touching
        any checkout, and nothing lingers behind.

        In worktree mode, after the fresh tree exists and the guard has
        passed, any work a previous aborted attempt of the same issue
        preserved is reapplied back into the tree (t-GH-459): the new
        session builds on what the earlier one already did instead of
        starting from origin/main. The reapply is skipped when this
        delivery's catch-up just started the branch again from main (the
        earlier branch did not apply): that line of work is kept on its kept
        branch, never carried onto main. ``task``, ``attempt`` and
        ``external_id`` give that event its run identity.
        """
        if self.worktrees_root is not None:
            self._refuse_while_held(branch=branch, external_id=external_id)
            self._ensure_worktree(branch)
            self._catch_up_with_main(branch=branch, task=task, attempt=attempt, external_id=external_id)
            if (
                not self._started_fresh_after_conflict
                and task is not None
                and attempt is not None
                and external_id is not None
            ):
                self._reapply_preserved_work(
                    branch=branch, task=task, attempt=attempt, external_id=external_id
                )
        else:
            self._refuse_while_held(branch=branch, external_id=external_id)
            self._ensure_shared_workspace(branch)
            self._catch_up_with_main(branch=branch, task=task, attempt=attempt, external_id=external_id)
        # Every commit the engine makes in this tree must be authored and
        # committed by dev-org's GitHub identity, whatever the host machine
        # has configured (GIT-R9): configured before the engine runs, so a
        # delivery never publishes a commit under the operator's login.
        self._apply_delivery_identity()

    def _ensure_shared_workspace(self, branch: str) -> None:
        """Legacy single-workspace prep: check ``workspace`` out onto ``branch``."""
        if not self.workspace.exists():
            message = f"workspace {self.workspace} does not exist"
            raise DeliveryError(message)
        # Refuse to start over uncommitted work before touching the tree.
        self._check_no_aborted_work(branch)
        # Fetch origin only when it exists (a local test repo has none).
        if self._git("remote").strip():
            self._git("fetch", "origin")
        # A repeat delivery reuses the branch; a first delivery creates it
        # from the fetched origin/main (never by resetting local main).
        existing = self._git("branch", "--list", branch).strip()
        if existing:
            self._git("checkout", branch)
        else:
            base = "origin/main" if self._git("remote").strip() else "main"
            self._git("checkout", "-b", branch, base)

    def _ensure_worktree(self, branch: str) -> None:
        """Create or reuse the delivery's own git worktree for ``branch``.

        A dedicated worktree under ``worktrees_root`` means two deliveries
        never share a checkout and an aborted run in one tree cannot block
        another issue (ADR-DEV-020). The worktree is created from the shared
        ``workspace`` at ``<worktrees_root>/<branch>``, so the branch lives in
        the same repository and shares its refs and object store. ``git
        worktree add`` uses the current ``origin/main`` as the base for a new
        branch, reproducing the legacy base rule (issue #173) without a
        checkout inside the shared workspace. The unfinished-work guard runs
        per worktree before anything is created or reused, exactly as it does
        in the shared workspace, so aborted work is reported and never erased.
        """
        if not self.workspace.exists():
            message = f"workspace {self.workspace} does not exist"
            raise DeliveryError(message)
        root = self.worktrees_root
        if root is None:  # unreachable from the caller; mypy narrowing for the type checker
            return
        if not root.exists():
            root.mkdir(parents=True, exist_ok=True)
        worktree = root / branch
        # Fetch origin only when it exists (a local test repo has none).
        if self._git_at(self.workspace, "remote").strip():
            self._git_at(self.workspace, "fetch", "origin")
        # A worktree for this branch may already exist (a previous run of the
        # same delivery): reuse it, and still guard its uncommitted work.
        listed = self._git_at(self.workspace, "worktree", "list", "--porcelain")
        if f"worktree {worktree}" in listed:
            self._active_worktree = worktree
            self._check_no_aborted_work(branch)
            return
        # Refuse to start over uncommitted work on a branch already checked
        # out anywhere else before creating anything.
        self._check_no_aborted_work(branch)
        exists = self._git_at(self.workspace, "branch", "--list", branch).strip()
        base = "origin/main" if self._git_at(self.workspace, "remote").strip() else "main"
        if exists:
            # An earlier run may have left the branch checked out in a working
            # folder other than this runner's own (an old engine run's checkout,
            # a hand-made tree): git then refuses ``worktree add`` with "already
            # used by worktree", and the delivery used to end at once with no
            # attempt (#726). Clear a stale holder when it is safe to, so the
            # delivery goes on instead of stopping on every retry.
            self._clear_stale_branch_holder(branch=branch, target=worktree, listed=listed)
            self._git_at(self.workspace, "worktree", "add", str(worktree), branch)
        else:
            self._git_at(self.workspace, "worktree", "add", "-b", branch, str(worktree), base)
        self._active_worktree = worktree

    def _clear_stale_branch_holder(self, *, branch: str, target: pathlib.Path, listed: str) -> None:
        """Remove a worktree that checks out ``branch`` elsewhere, when it is safe.

        A branch is already used by at most one worktree, so there is at most
        one holder besides this runner's own ``target``. When that holder is
        clean (no uncommitted changes) and not locked (no live process), the
        runner removes the holder's worktree — which keeps the branch and every
        commit it carries — and the delivery proceeds exactly as if the branch
        were free. A holder that is locked or dirty is a folder another process
        or a person is using: the runner leaves it alone and refuses, naming
        the folder and the reason in the message, so the issue's trace line
        tells the operator where the branch lives and why dev-org did not touch
        it. A holder whose folder is gone is pruned (its registry entry only),
        so nothing of value is ever removed.
        """
        for entry in _worktree_entries(listed):
            if str(entry["branch"]) != f"refs/heads/{branch}":
                continue
            holder = pathlib.Path(str(entry["path"]))
            if holder == target:
                continue  # this runner's own worktree; already handled elsewhere
            self._release_or_refuse_held_branch(holder=holder, branch=branch, locked=bool(entry["locked"]))

    def _release_or_refuse_held_branch(self, *, holder: pathlib.Path, branch: str, locked: bool) -> None:
        """Release a stale branch-holder worktree, or refuse when it is in use.

        ``locked`` is git's own "in use / do not touch" signal (``git worktree
        lock``), so a locked holder is refused at once. The shared ``workspace``
        is this delivery's own base checkout; it is never "stale" even when a
        previous run left it on the delivery branch, so a holder at that path is
        refused, never removed. A holder whose folder no longer exists is pruned
        rather than removed — there is no tree left to own, only a stale
        registry entry. A holder with uncommitted changes is refused, never
        discarded. Only a clean, existing, unlocked holder elsewhere is removed,
        and removing its worktree keeps the branch and its commits (a shared
        ref in this repository).
        """
        if locked:
            self._refuse_held_branch(holder, branch, why="a live process has it locked (git worktree lock)")
        if holder == self.workspace:
            self._refuse_held_branch(holder, branch, why="it is dev-org's own shared checkout")
        if not holder.exists():
            self._git_at(self.workspace, "worktree", "prune")
            return
        if self._git_at(holder, "status", "--porcelain").strip():
            self._refuse_held_branch(holder, branch, why="it holds uncommitted changes")
        self._git_at(self.workspace, "worktree", "remove", str(holder))

    @staticmethod
    def _refuse_held_branch(holder: pathlib.Path, branch: str, *, why: str) -> None:
        """Refuse a delivery whose branch a live working folder holds.

        The folder is doing real work or belongs to a live process, so dev-org
        must not remove it. The message names the folder and the reason, so the
        issue's trace line tells the operator exactly where the branch lives;
        the reason code tells the loop this is not a failure a retry could pass
        while the folder stands (it is left alone, never hammered).
        """
        message = (
            f"branch {branch} is checked out in working folder {holder}; "
            f"{why}, so dev-org leaves it alone. Finish or release the work "
            "there, then retry."
        )
        raise DeliveryError(message, reason="branch_held_live")

    def _apply_delivery_identity(self) -> None:
        """Configure this tree's git identity to dev-org's (GIT-R9).

        The delivery's own git configuration is repository-local, so it is
        picked up by every commit made in this tree -- the engine's own
        commit or its adapter's safety-net commit alike -- and it never
        touches the operator's global git identity. Setting both name and
        email stops git from inventing a default or refusing the commit.
        """
        name, email = delivery_identity()
        for args in (("config", "user.name", name), ("config", "user.email", email)):
            self._git(*args)

    def _remove_worktree(self, branch: str) -> None:
        """Remove the delivery's worktree after its PR merges or the issue is abandoned.

        A merged or abandoned branch no longer needs a working tree; leaving it
        would accumulate stale checkouts under ``worktrees_root``. The folder is
        never destroyed outright: it is moved whole under the state keep tree
        (``keep/``) first, and git's registration is pruned (t-GH-873), so a
        careless removal can never lose the work for good. Uncommitted work is
        never discarded: a worktree that still has uncommitted changes is
        reported instead of being force-removed. A trace event names what was
        kept and the command that restores it. Best-effort and idempotent.
        """
        if self.worktrees_root is None:
            return
        worktree = self.worktrees_root / branch
        listed = self._git_at(self.workspace, "worktree", "list", "--porcelain")
        if f"worktree {worktree}" not in listed:
            return  # already gone; nothing to do
        self._active_worktree = worktree
        status = self._git("status", "--porcelain").strip()
        if status:
            message = (
                f"worktree for {branch} still has uncommitted work; refusing to remove it. "
                "Resume and finish the work, or discard the branch, then retry."
            )
            raise DeliveryError(message)
        kept = keep.move_folder_aside(worktree, self.worktrees_root.parent)
        self._git_at(self.workspace, "worktree", "prune")
        keep.purge_expired(self.worktrees_root.parent)
        self._emit(keep.trace_payload_from_folder(worktree, kept))
        self._active_worktree = None

    def _preserve_aborted_worktree(
        self,
        *,
        branch: str,
        task: Task,
        attempt: Attempt,
        external_id: str,
    ) -> str:
        """Preserve an aborted attempt's uncommitted work and remove its worktree.

        Called only when the current attempt has ended without opening a PR
        (the engine/budget failure path, or a later rebase/push/verify/gateway
        error that stopped before ``open_pr``). In worktree mode the runner
        owns the worktree it created, so it can heal its own abort: any
        uncommitted work is stashed into the shared repository under a stable
        label naming the issue and the interruption time (t-GH-459, DEL-R8) —
        never overwritten, never silently discarded — the worktree is removed,
        and a plain note naming how to recover the stash is returned so the
        caller can log it. Leaving the tree would make the blockage script
        count this branch as an aborted delivery and stop the whole loop until
        a person stashes and removes it by hand (the Dec 2026 nights); healing
        here keeps the night moving while the work stays recoverable.

        A never-started attempt (no worktree, or the legacy single-workspace
        mode) changes nothing and returns empty: the shared tree is never ours
        to remove, and an in-flight session is never touched because this runs
        only at the moment this attempt itself exits. A worktree whose branch
        now carries uncommitted work that cannot be stashed refuses rather than
        discards it. Best-effort and idempotent.
        """
        if self.worktrees_root is None or self._active_worktree is None:
            return ""
        worktree = self.worktrees_root / branch
        listed = self._git_at(self.workspace, "worktree", "list", "--porcelain")
        if f"worktree {worktree}" not in listed:
            self._active_worktree = None
            return ""
        self._active_worktree = worktree
        status = self._git("status", "--porcelain").strip()
        note = ""
        if status:
            note = self._stash_uncommitted_work(branch=branch, external_id=external_id)
            self._emit(
                {
                    "event_type": "attempt.preserved",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {
                        "branch": branch,
                        "issue": external_id,
                        "label": note,
                    },
                }
            )
        # The tree is clean now (nothing to preserve, or the stash succeeded),
        # so removal proceeds: it refuses only on leftover dirt, a last line of
        # defence rather than a routine blocker on the abort path.
        self._remove_worktree(branch)
        return note

    def _stash_uncommitted_work(self, *, branch: str, external_id: str) -> str:
        """Stash the worktree's uncommitted work into the shared repo; return a note.

        ``git stash push --include-untracked`` records the working tree into
        the shared repository's stash (worktrees share one object store), with
        a stable label naming the issue and the interruption time (t-GH-459,
        DEL-R8) so it is findable and never mistaken for engine history. The
        note the caller logs names the shared workspace and the stash message,
        so a person (or the morning report) can recover the work with
        ``git -C <workspace> stash list`` / ``stash apply``. A work tree that
        still differs after the push (the stash failed) refuses rather than
        drop the work, matching the unfinished-work guard (issue #176).
        """
        message = self._abort_stash_message(branch=branch, external_id=external_id)
        self._git("stash", "push", "--include-untracked", "-m", message)
        status = self._git("status", "--porcelain").strip()
        if status:
            message = (
                f"aborted delivery for {external_id} left uncommitted work that "
                "could not be stashed; refusing to discard it. Recover by hand, "
                "then retry."
            )
            raise DeliveryError(message)
        return (
            f'aborted work preserved as stash "{message}" in {self.workspace} '
            f"(recover: git -C {self.workspace} stash list)"
        )

    @staticmethod
    def _abort_stash_message(*, branch: str, external_id: str) -> str:
        """The stable label naming an aborted delivery's preserved work (t-GH-459, DEL-R8).

        The message names the issue and the interruption time so a human can
        tell one aborted delivery from another in ``git stash list``, and the
        time makes the label stable and unique: repeated aborts of the same
        issue each get their own stash entry, never overwriting an earlier one.
        The reader of ``dev-org preserved ... on ... at ...`` knows which issue
        and which interruption the stash preserves, and the message reads as a
        recovery pointer rather than a commit.
        """
        moment = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return f"dev-org preserved {external_id} on {branch} at {moment}"

    def _reapply_preserved_work(
        self,
        *,
        branch: str,
        task: Task,
        attempt: Attempt,
        external_id: str,
    ) -> None:
        """Reapply a previous aborted attempt's preserved work into this attempt's tree.

        When an earlier attempt of the same issue aborted, its uncommitted work
        was stashed under a stable ``dev-org preserved`` label in the shared
        repository (t-GH-524, t-GH-459). The fresh worktree this attempt now
        runs in must start from that work, never from origin/main: the session
        builds on what the previous one already did (the progress requirements).
        The newest preserved stash for this issue is applied into the active
        worktree and then dropped, so a restart applies it exactly once
        (idempotent) and the stash itself is never committed — it is the
        ordinary working-tree work the engine builds on and commits as its own.

        A preserved stash is a stash entry, not uncommitted working-tree dirt:
        it never triggers ``_check_no_aborted_work`` (which refuses only live
        work a person or a live session left in a tree), and applying it here,
        after the guard has passed on the clean tree, never erases a live
        session's work. A stash that no longer applies (main moved under it)
        is a documented blockage, never a force-resolved overwrite: it is left
        in place for a person to recover, and this attempt's failure to reuse
        it surfaces as a refusal rather than losing the work.
        """
        stash = self._preserved_stash_for(branch=branch, external_id=external_id)
        if stash is None:
            return
        applied = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "stash", "apply", stash],
            cwd=self._active_dir(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if applied.returncode == 0:
            # A clean apply consumed the stash once; drop it so a restart never
            # re-applies the same preserved work again (idempotent).
            self._git("stash", "drop", stash)
            self._emit(
                {
                    "event_type": "attempt.reused",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {
                        "branch": branch,
                        "issue": external_id,
                        "label": stash,
                    },
                }
            )
            return
        # A conflicted apply (return code non-zero) left partial content in the
        # tree and the stash intact. The worktree was fresh and clean before the
        # apply, so restore it, keep the work in the stash, and surface a
        # documented blockage naming how to recover it rather than
        # force-resolving over it.
        self._git("reset", "--hard", "HEAD")
        self._git("clean", "-fd")
        message = (
            f"could not reapply the preserved work of an aborted delivery for "
            f"{external_id} (stash {stash}) onto {branch}; the preserved work is "
            "kept in the stash, recoverable by hand, and not overwritten. "
            "Resume it by hand, then retry."
        )
        raise DeliveryError(message)

    def _preserved_stash_for(self, *, branch: str, external_id: str) -> str | None:
        """The reflog name of the newest preserved stash for this delivery, or None.

        Scans the shared repository's stash list for entries whose label names
        this delivery's own ``dev-org preserved <issue> on <branch>`` marker
        (the label the abort path writes), so it finds exactly the work an
        earlier aborted attempt of the same issue preserved. ``git stash list``
        prints newest first, so the first match is the freshest preserved stash.
        Returns its ``stash@{N}`` reflog name, which ``git stash apply``/``drop``
        accept; the preserved work lives in the stash only (never a delivery
        commit), and a restart consumes it once.
        """
        try:
            stash_list = self._git("stash", "list", "--format=%gd%x09%gs").strip()
        except DeliveryError:
            return None  # no stash list in this repository
        prefix = f"dev-org preserved {external_id} on {branch}"
        for line in stash_list.splitlines():
            ref, _, subject = line.partition("\t")
            subject = subject.strip()
            # ``git stash list`` presents each label as ``On <branch>: <label>``,
            # so the preserved label sits after that prefix; matching it anywhere
            # in the reflog subject finds exactly this delivery's preserved work.
            if prefix in subject:
                return ref.strip()
        return None

    def _check_no_aborted_work(self, branch: str) -> None:
        """Refuse to start a fresh delivery over uncommitted work on the branch.

        An aborted delivery leaves work uncommitted in the tree. Starting a
        new session over it would silently overwrite or confuse it, so the
        delivery stops with a concrete message naming the branch and the
        choice (resume and finish the work, or discard the branch) instead.
        """
        status = self._git("status", "--porcelain").strip()
        if not status:
            return
        files = [line.split()[-1] if line.split() else line for line in status.splitlines() if line.strip()]
        listing = ", ".join(files[:10])
        message = (
            f"branch {branch} has uncommitted work from an aborted delivery "
            f"({listing}); refusing to start a fresh session over it. Resume "
            "and finish the work, or discard the branch, then retry."
        )
        raise DeliveryError(message)

    def _rebase_onto_main(self, *, branch: str) -> None:
        """Rebase the working branch on the latest main before opening the PR.

        dev-org owns this coordination: it fetches main, checks whether the
        branch is behind, and rebases it when it is, so the delivery is not
        left BEHIND for someone to fix later. A rebase conflict is a
        documented blockage, never force-resolved: the engine's work must
        not be silently rewritten.
        """
        detail = self._try_rebase_onto_main()
        if detail:
            message = f"rebase of {branch} onto main conflicted; documented, not force-resolved: {detail}"
            raise DeliveryError(message)

    def _catch_up_with_main(
        self,
        *,
        branch: str,
        task: Task | None = None,
        attempt: Attempt | None = None,
        external_id: str | None = None,
    ) -> None:
        """Bring an existing delivery branch up to main before the engine starts.

        A branch from an earlier attempt can be days old. The engine and its
        tests would then run that old code, which may lack later safety
        fixes: on 11.12 an attempt on a branch from the day before wrote
        test rows into the operator's log. A clean rebase is done now and
        the trace records it as ``attempt.caught_up``: the earlier work was
        reused onto main.

        A conflict is no longer left for the rebase after the engine, which
        used to end the delivery with a result-1 failure after a full engine
        turn (13 December: #347, #407 and #664 cycled like this, t-GH-799).
        Instead the delivery keeps the branch's work as a kept branch, moves
        the branch onto origin/main, and starts again from main; the trace
        records it as ``attempt.restarted`` naming the kept branch, so the
        trace always says which of the two happened. ``task``, ``attempt``
        and ``external_id`` give the trace events their run identity; when
        they are absent (a test calling this prep step directly) nothing is
        journaled.
        """
        detail = self._try_rebase_onto_main()
        if not detail:
            if (
                self._last_rebase_happened
                and task is not None
                and attempt is not None
                and external_id is not None
            ):
                self._emit(
                    {
                        "event_type": "attempt.caught_up",
                        "task_id": task.id,
                        "attempt_id": attempt.id,
                        "external_id": external_id,
                        "source": "dev-org",
                        "occurred_at": self._now().isoformat(),
                        "payload": {"branch": branch, "issue": external_id},
                    }
                )
            return
        kept = self._keep_conflicted_branch_work(branch=branch)
        self._reset_branch_onto_main()
        self._started_fresh_after_conflict = True
        if task is not None and attempt is not None and external_id is not None:
            self._emit(
                {
                    "event_type": "attempt.restarted",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": self._now().isoformat(),
                    "payload": {"branch": branch, "issue": external_id, "kept": kept},
                }
            )
        print(  # noqa: T201
            f"{branch} could not catch up with main before the engine; "
            f"its work is kept on {kept}, and the delivery starts again from "
            f"main (conflict: {detail})",
            file=sys.stderr,
        )

    def _refuse_while_held(self, *, branch: str, external_id: str | None = None) -> None:
        """Refuse a re-pick whose fresh start is less than an hour old (t-GH-799 AC3).

        When a delivery had to start again from main because its earlier
        branch did not apply, and that attempt then ended, the issue must not
        be picked again in the same hour unless something changed. The kept
        branch records when; the repository records whether anything changed.
        When the newest kept branch for this issue is less than
        ``BRANCH_RETRY_HOLD_S`` old and the delivery branch still sits
        exactly on origin/main -- main has not moved, and a person has not
        fixed the branch -- the pick is refused here, before the engine (and
        before any worktree is created), so the loop cannot burn another
        engine turn on the same un-applying work within the hour.

        The refusal releases itself as soon as the hold's own condition
        stops holding: origin/main moved under the branch, or the branch was
        moved (a person's fix), either of which makes the branch differ from
        origin/main. The reason code the refusal carries tells the loop this
        is one of the deterministic failures a retry would only repeat.
        """
        kept = self._newest_kept_branch(branch=branch)
        if kept is None:
            return
        if self._now().timestamp() - kept.created_at > BRANCH_RETRY_HOLD_S:
            return
        if not self._git("remote").strip():
            return  # a local working copy (a test) has no main to move under it
        self._git("fetch", "origin")
        base = self._git("rev-parse", "origin/main").strip()
        head = self._git("rev-parse", branch).strip()
        if head != base:
            return  # something changed: main moved, or the branch was fixed
        message = (
            f"the earlier branch for {external_id or branch} did not apply to "
            "main and the delivery started again from main less than an hour "
            f"ago; the issue is held until main moves or the branch is fixed "
            f"(the work that did not apply is kept on {kept.name})."
        )
        raise DeliveryError(message, reason="branch_did_not_apply")

    def _newest_kept_branch(self, *, branch: str) -> _KeptBranch | None:
        """The newest kept branch preserving this delivery's earlier work, or None.

        Scans the shared repository's local branches for the
        ``kept/<base>-<moment>`` names the conflict path writes (t-GH-799),
        where ``<base>`` is the issue's own branch without its ``devorg/``
        prefix and ``<moment>`` the UTC time the delivery restarted from main.
        The newest is decided by that moment, read back off the name, so the
        hour hold needs no other bookkeeping. Returns None when no kept
        branch exists for this delivery.
        """
        base = branch.removeprefix("devorg/")
        listed = self._git("branch", "--list", f"{_KEPT_BRANCH_PREFIX}{base}-*").strip()
        kept: list[_KeptBranch] = []
        for name in (line.strip() for line in listed.splitlines() if line.strip()):
            match = re.search(r"-(\d{8}T\d{6}Z)$", name)
            if match is None:
                continue
            moment = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            kept.append(_KeptBranch(name=name, created_at=int(moment.timestamp())))
        if not kept:
            return None
        return max(kept, key=lambda item: item.created_at)

    def _keep_conflicted_branch_work(self, *, branch: str) -> str:
        """Keep the branch's conflicted work under a kept branch; return its name.

        t-GH-799 AC1: when an earlier attempt's branch cannot be brought up
        to date with main, the delivery keeps that branch's work as a kept
        branch -- ``kept/<base>-<moment>`` pointing at the branch's head --
        and starts again from main, instead of ending. The kept branch is an
        ordinary local ref: never pushed, never removed by the runner, so a
        person or the next attempt reads the work that did not apply from it.
        Uncommitted work on the branch refuses the keep rather than being
        silently discarded, exactly like the unfinished-work guard (issue
        #176).
        """
        status = self._git("status", "--porcelain").strip()
        if status:
            message = (
                f"branch {branch} has uncommitted work that cannot be carried "
                "onto main; refusing to start again from main over it. Commit, "
                "keep or discard the work by hand, then retry."
            )
            raise DeliveryError(message)
        base = branch.removeprefix("devorg/")
        moment = self._now().strftime("%Y%m%dT%H%M%SZ")
        name = f"{_KEPT_BRANCH_PREFIX}{base}-{moment}"
        self._git("branch", name, branch)
        return name

    def _reset_branch_onto_main(self) -> None:
        """Move the delivery branch onto origin/main so the engine starts fresh.

        t-GH-799 AC1: after the conflicted work is kept, the branch itself is
        reset to origin/main -- the exact base a delivery always rebases onto
        (issue #173) -- so this attempt really starts from main, never from
        the stale base that did not apply.
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        self._git("reset", "--hard", base)

    def _try_rebase_onto_main(self) -> str:
        """Rebase the active branch onto origin/main when behind; the conflict, or ``""``.

        Record on ``self._last_rebase_happened`` whether a rebase actually
        rewrote the branch, so the caller can tell a real catch-up (the
        earlier work was reused onto main, t-GH-799) from a branch that was
        already up to date or a first delivery.
        """
        self._last_rebase_happened = False
        if not self._git("remote").strip():
            return ""  # a local working copy (a test) has no main to move under it
        self._git("fetch", "origin")
        # merge-base --is-ancestor exits 0 when already up to date (no rebase
        # needed) and 1 when the branch is behind main.
        ancestor = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "merge-base", "--is-ancestor", "origin/main", "HEAD"],
            cwd=self._active_dir(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if ancestor.returncode == 0:
            return ""  # already up to date; nothing to rebase
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "rebase", "origin/main"],
            cwd=self._active_dir(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if done.returncode != 0:
            self._git("rebase", "--abort")
            return done.stderr.strip()[-200:] or "conflict"
        self._last_rebase_happened = True
        return ""

    def _push(self, *, branch: str) -> None:
        """Push the branch to origin so the PR has a head.

        A local working copy with no remote (a test) skips the push: the
        git double records the PR by branch alone. dev-org pushes only a
        branch it would have named itself (GIT-R2): a branch that does not
        match the delivery pattern of GIT-E8 is someone else's (a person's
        branch, or a reused generation-1 form) and is never pushed.
        """
        if not is_delivery_branch(branch):
            message = (
                f"refusing to push {branch!r}: it is not a delivery branch of "
                "the pattern dev-org names its own deliveries with (GIT-E8)"
            )
            raise DeliveryError(message)
        if not self._git("remote").strip():
            return
        listed = self._git("ls-remote", "origin", f"refs/heads/{branch}").split()
        if not listed:
            self._git("push", "-u", "origin", branch)
            return
        old = listed[0]
        local = self._git("rev-parse", branch).strip()
        self._git("fetch", "-q", "origin", f"refs/heads/{branch}")
        ancestor = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "merge-base", "--is-ancestor", old, local],
            cwd=self._active_dir(),
            capture_output=True,
            check=False,
        )
        if ancestor.returncode != 0:
            # An earlier attempt left a branch of the same name that this
            # attempt did not grow from, so a plain push is refused and the
            # delivery ended with nothing to show (14 December). dev-org owns
            # the branch: it keeps the old tip under a tag, then replaces it.
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            self._git("push", "origin", f"{old}:refs/tags/replaced/{branch}/{stamp}")
        self._git("push", "-u", f"--force-with-lease=refs/heads/{branch}:{old}", "origin", branch)

    def _head(self, *, branch: str) -> str:
        """The branch's head commit after the rebase and push (issue #168).

        This is the verified, published head that the PR must record: the
        engine's reported commit may have been rewritten by the rebase onto
        main, so the evidence against the PR is the branch's actual HEAD, in
        the workspace that has the branch checked out.
        """
        return self._git("rev-parse", branch).strip()

    def _expunge_changelog_edits(self, branch: str) -> None:
        """Take a hand changelog edit out of the delivery before the push.

        A changelog converges on main by the operator's hand (GIT-R25); a change
        the engine made to one must not stay on dev-org's own branch or the
        changelog check refuses the delivery (t-GH-868 AC2). When the delivery
        range changed a changelog file, this rewrites the range so the changelog
        stays at main's content in every commit (the edit is taken out of the
        work), then records an empty commit naming why, so the check passes and
        the purpose is on the log. Nothing is changed when the range touched no
        changelog file.
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            changed = self._git("diff", "--name-only", f"{base}..{branch}")
        except DeliveryError:
            return
        changelogs = [
            name.strip()
            for name in changed.splitlines()
            if name.strip() and _CHANGELOG_RE.match(pathlib.PurePosixPath(name.strip()).name)
        ]
        if not changelogs:
            return
        self._rewrite_changelog_to_main(base=base, branch=branch, changelogs=changelogs)
        # The rewrite removed the edit from every commit; the one empty commit
        # with the explanatory subject records why, and changes no file, so the
        # changelog check still passes for it.
        self._git("commit", "--allow-empty", "-m", _CHANGELOG_EXPUNGE_SUBJECT)

    def _rewrite_changelog_to_main(self, *, base: str, branch: str, changelogs: list[str]) -> None:
        """Rewrite the delivery range so every changelog file is main's.

        ``git filter-branch`` re-applies the range, and its ``--tree-filter``
        runs once per commit against that commit's working tree; checking out
        the changelog paths from ``base`` makes every commit in the delivery
        carry exactly the operator's changelog content, so the hand edit is gone
        from history. The ``git checkout`` restores each path (a path main no
        longer has is removed), matching main.
        """
        tree_filter = "git checkout " + base + " -- " + " ".join(repr(path) for path in changelogs)
        git_bin = self._git_bin()
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [
                git_bin,
                "filter-branch",
                "-f",
                "--tree-filter",
                tree_filter,
                "--",
                f"{base}..{branch}",
            ],
            cwd=self._active_dir(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if done.returncode != 0:
            detail = done.stderr.strip()[-200:]
            message = f"could not take the changelog edit out of the delivery: {detail}"
            raise DeliveryError(message)

    def _ensure_delivery_trailers(self, branch: str) -> None:
        """Write the delivery trailers onto every delivery commit (GIT-R7).

        dev-org ends each commit in the delivery range with ``Issue``,
        ``Attempt``, ``Engine``, ``Model`` and ``Session``, in order, once
        each, from its own record (the issue, the attempt, the engine and
        model it chose, and the attempt's own session identity), replacing
        any lines the engine already used those keys for. The rewrite changes
        only the message lines, never a tree. The result is read back with
        ``git interpret-trailers --parse`` by the caller's evidence or by a
        test, so the trailers are a verified fact, not a claim.
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        trailers = delivery_trailers(
            issue=self._issue_number,
            attempt=self._attempt.id,
            engine=self.engine_name,
            model=self.model,
            session=self.session_id,
        )
        subjects = self._git("log", "--format=%h", f"{base}..{branch}").splitlines()
        if not subjects:
            return  # no delivery commits (a test engine made none); nothing to write
        script = self._trailer_filter_script(trailers)
        git_bin = self._git_bin()
        try:
            done = subprocess.run(  # noqa: S603 - git with our own arguments
                [
                    git_bin,
                    "filter-branch",
                    "-f",
                    "--prune-empty",
                    # A tool's cache folder is never part of a change (issue
                    # #943): it is taken out of every delivery commit here.
                    "--index-filter",
                    _CACHE_FILTER,
                    "--msg-filter",
                    f"{sys.executable} {script}",
                    "--",
                    f"{base}..{branch}",
                ],
                cwd=self._active_dir(),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        finally:
            pathlib.Path(script).unlink(missing_ok=True)
        if done.returncode != 0:
            detail = done.stderr.strip()[-200:]
            message = f"could not write the delivery trailers: {detail}"
            raise DeliveryError(message)

    def _trailer_filter_script(self, trailers: str) -> str:
        """A temporary msg-filter script that appends the delivery trailers.

        filter-branch runs its msg-filter through a shell, so a ``-c "..."`
        program with embedded quotes does not survive it; a plain script path
        does. The script carries the trailer rule inline and never imports
        the package, so it runs in any workspace and interpreter whether or
        not dev-org is importable there. It replaces any line with one of the
        four owned keys and keeps every other line exactly as it was.
        """
        keys = "{" + ", ".join(repr(key.lower()) for key in TRAILER_KEYS) + "}"
        trailer_literal = repr(trailers)
        source = (
            "import sys\n"
            f"KEYS = {keys}\n"
            f"TRAILERS = {trailer_literal}\n"
            "def owned(line):\n"
            '    head, _, _ = line.partition(":")\n'
            "    return head.strip().lower() in KEYS\n"
            "def main():\n"
            '    lines = sys.stdin.read().rstrip("\\n").splitlines()\n'
            "    kept = [line for line in lines if not owned(line)]\n"
            # A repeat pass on a message that already carries the trailers
            # leaves their blank separator line behind; drop trailing blanks so
            # the fresh trailers get exactly one blank line, once (GIT-R7 is
            # idempotent: the record keeps the same four keys in the same order).
            "    while kept and not kept[-1].strip():\n"
            "        kept.pop()\n"
            "    if not kept:\n"
            '        sys.stdout.write(TRAILERS + "\\n")\n'
            "    else:\n"
            '        sys.stdout.write("\\n".join(kept) + "\\n\\n" + TRAILERS + "\\n")\n'
            "main()\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fetch:
            fetch.write(source)
        return fetch.name

    def _check_delivery_messages(self, branch: str) -> None:
        """Run the whole message table over the delivery commits (GIT-R3).

        Every commit in the delivery range is judged against every row of
        the machine-checked message table that applies. A row that fails is
        printed to stderr, one line per fault, and the delivery refuses here
        (before anything is pushed) so the engine or the next attempt reads
        the faults and rewrites the message. A clean range is silent.
        """
        faults = self._delivery_message_faults(branch)
        if not faults:
            return
        for fault in faults:
            print(fault, file=sys.stderr)  # noqa: T201
        detail = f"the delivery's commit messages fail the message table ({len(faults)} fault(s))"
        raise DeliveryError(detail)

    def _delivery_message_faults(self, branch: str) -> list[str]:
        """Each message-table fault on the delivery commits, one line per fault."""
        base = "origin/main" if self._git("remote").strip() else "main"
        shas = self._git("log", "--format=%H", f"{base}..{branch}").splitlines()
        faults: list[str] = []
        for sha in shas:
            message = self._git("log", "-1", "--format=%B", sha)
            numstat = self._git("show", "--numstat", "--format=", sha)
            changed_lines, names = _numstat(numstat)
            # The one changelog revert dev-org itself made (t-GH-868 AC2) is not
            # a hand edit: it restores the changelog to main and says why, so the
            # changelog check holds no fault for that single commit.
            judged_names: tuple[str, ...] = tuple(names)
            if _is_changelog_expunge(message):
                judged_names = tuple(
                    name for name in names if not _CHANGELOG_RE.match(pathlib.PurePosixPath(name).name)
                )
            faults.extend(
                f"{sha[:8]}: {fault}"
                for fault in message_faults(message, changed_lines=changed_lines, file_names=judged_names)
            )
        return faults

    def _mend_delivery_messages(self, branch: str, *, task: Task, attempt: Attempt, budget: int) -> None:
        """Give the engine one turn to rewrite the commit messages the table refused (issue #943).

        The engine wrote the messages and knows what each change is for, so it
        rewrites them; dev-org only names the faults. A turn that fails is not
        a new stop: the message check that follows decides.
        """
        faults = self._delivery_message_faults(branch)
        if not faults:
            self._check_delivery_messages(branch)
            return
        mandate = (
            "The commit messages on this branch fail dev-org's message table. "
            "Rewrite only the messages (git rebase with reword, or git commit "
            "--amend for the last one); change no file. Keep every subject at "
            f"most {_SUBJECT_LIMIT} characters. The faults:\n" + "\n".join(faults)
        )
        self._emit(
            {
                "event_type": "commit_messages.handed_back",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": task.external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {"faults": faults},
            }
        )
        with suppress(EngineError):
            self.engine.deliver_issue(
                task=task,
                attempt=attempt,
                mandate=mandate,
                budget=f"{budget}s",
                workspace=str(self._active_dir()),
            )
        self._ensure_delivery_trailers(branch)
        self._check_delivery_messages(branch)

    def _keep_partial_tag(self, *, branch: str, external_id: str) -> str:
        """Tag the branch's committed work under ``partial/`` before its tree goes (issue #943).

        Every stop removes the delivery's working copy; a commit only the
        removed tree pointed at would be lost but for a person's hand. The
        tag lives in the shared repository and, best-effort, on origin. A
        branch with no commits of its own needs no tag; returns a note, or "".
        """
        try:
            base = "origin/main" if self._git_at(self.workspace, "remote").strip() else "main"
            ahead = self._git_at(self.workspace, "rev-list", "--count", f"{base}..{branch}").strip()
            if not ahead or int(ahead) == 0:
                return ""
            moment = self._now().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            tag = f"partial/{external_id}/{moment}"
            self._git_at(self.workspace, "tag", tag, branch)
        except DeliveryError, ValueError:
            return ""
        with suppress(DeliveryError):
            if self._git_at(self.workspace, "remote").strip():
                self._git_at(self.workspace, "push", "origin", f"refs/tags/{tag}")
        return f"committed work kept as tag {tag}."

    def _end_leftover_processes_in_folder(self, external_id: str) -> None:
        """End engine processes left running in the delivery's folder (t-GH-879).

        On 14 December an engine left its ``uv run dev-org check`` running in
        a delivery folder after the delivery's session ended; it then ran on
        its own for 25 minutes, halving both that run and the delivery's own
        check and writing the same result file. Before dev-org runs its own
        check here, it ends any engine-started process still in the delivery
        folder, so a leftover can no longer outlast its session or double up
        with the real check. Only a process that carries the engine's owner
        mark is ended: a process a person started by hand has no mark and is
        never dev-org's to stop. One trace event names each process ended, so
        the follow stream shows the clean-up as it happened; best-effort like
        every runner event.
        """
        leftovers = [info for info in proc.processes_with_cwd(self._active_dir()) if info.owner is not None]
        if not leftovers:
            return
        for info in leftovers:
            proc.kill(info.pid)
        self._emit(
            {
                "event_type": "delivery.reaped_processes",
                "task_id": f"t-{external_id}",
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "folder": str(self._active_dir()),
                    "processes": [{"pid": info.pid, "command": info.command} for info in leftovers],
                },
            }
        )

    def _verify(self, *, branch: str, external_id: str = "") -> dict[str, object]:
        """Run the project's own documented checks on the branch; measured.

        Each command in ``verify_commands`` runs in the workspace with the
        branch checked out, so the result is the project's real gates, not a
        claim. A failure is reported, never hidden; a project with no
        documented checks is reported as such (no verification is invented).
        Each check runs within ``verify_budget_s`` (derived from the suite's
        own measured duration, t-GH-633); a check that outruns that budget is
        reported as a failed check carrying a timeout line, never silently
        dropped and never left to take the loop down. The budget itself is
        reported alongside each result the way the result tail is, so a
        check that comes near it is visible, not silent.
        """
        self._end_leftover_processes_in_folder(external_id)
        results: list[dict[str, object]] = []
        # Every check runs with the attempt's own dev-org home (#647): a test
        # that runs ``dev-org stop`` or writes ``follow.jsonl`` reaches the
        # attempt's sandbox, never the live loop's marker or trace. The XDG
        # folders move too, so the code of an old branch, which knows no
        # dev-org override, stays in the sandbox as well. The checks also get
        # ``TMPDIR`` inside this attempt's work folder (t-GH-823), so nothing a
        # check writes transiently lands in /tmp (which lives in memory on the
        # rig); the folder is removed once the checks are done.
        tmpdir = self._checks_scratch()
        env = {**os.environ, **forms.check_sandbox(self._active_dir())}
        if tmpdir is not None:
            env["TMPDIR"] = str(tmpdir)
            env["TMP"] = str(tmpdir)
        try:
            for command in self.verify_commands:
                started = time.monotonic()
                try:
                    done = run_check(command, cwd=self._active_dir(), env=env, timeout=self.verify_budget_s)
                except subprocess.TimeoutExpired as timeout:
                    # A check that outran its budget is a failed check, not a
                    # crash: the delivery keeps moving and the PR reports the
                    # timeout, so the loop cannot be stranded by the very bound
                    # it sets.
                    elapsed = time.monotonic() - started
                    results.append(
                        {
                            "command": command,
                            "passed": False,
                            "timeout": True,
                            "elapsed_s": round(elapsed),
                            "budget_s": self.verify_budget_s,
                            "tail": [f"timed out after {self.verify_budget_s}s ({timeout!r})"],
                        }
                    )
                    continue
                elapsed = time.monotonic() - started
                results.append(
                    {
                        "command": command,
                        "passed": done.returncode == 0,
                        "elapsed_s": round(elapsed),
                        "budget_s": self.verify_budget_s,
                        "tail": (done.stdout or done.stderr).strip().splitlines()[-6:],
                    }
                )
        finally:
            if tmpdir is not None:
                shutil.rmtree(tmpdir, ignore_errors=True)
        return {
            "branch": branch,
            "results": results,
            "ran_any": bool(self.verify_commands),
            "budget_s": self.verify_budget_s,
        }

    def _checks_scratch(self) -> pathlib.Path | None:
        """A per-attempt scratch folder for the checks' own temporary files.

        A subfolder of the work folder (t-GH-823), named by the active branch,
        so two deliveries never share one and a later clean-up can tell them
        apart. The checks get ``TMPDIR`` pointing at it, so nothing a check
        writes transiently lands in /tmp; ``_verify`` removes it once the
        checks are done. ``None`` when there is no active branch to name it.
        """
        if not self.scratch_root or not self._active_dir().name:
            return None
        name = self._active_dir().name
        folder = self.scratch_root / f"{name}-checks"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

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

    def _pr_body(  # noqa: PLR0913 - the evidence fields plus the outcome record and budget
        self,
        *,
        external_id: str,
        branch: str,
        title: str,
        report: EngineReport | None,
        verification: dict[str, object],
        verified_head: str,
        outcome: AttemptOutcome,
        budget_s: int,
    ) -> str:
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
        number = external_id.removeprefix("GH-").removeprefix("#")
        ran_any = bool(verification.get("ran_any"))
        checks_passed = _checks_passed(verification)
        # RULE: a self-delivered PR body opens with its status line
        parts = [
            _state_line(outcome),
            _needs_line(outcome, number),
            _written_line(self._now(), checks_passed=checks_passed, checks_ran=ran_any),
            "",
        ]
        parts.extend(self._intent_part(report=report, title=title))
        parts.extend(self._changed_part(report=report))
        parts.extend(self._criteria_part(outcome))
        parts.extend(self._reviewer_part(report=report, outcome=outcome, external_id=external_id))
        parts.extend(["## How it was checked", _checked_text(verification, verified_head), ""])
        parts.extend(
            self._details_part(number=number, branch=branch, verified_head=verified_head, budget_s=budget_s)
        )
        if outcome.complete:
            # RULE: a self-delivered PR body always ends with its Closes line
            parts.append(f"Closes #{number}")
        else:
            parts.append(_part_of_line(external_id))
        return "\n".join(parts).rstrip()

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

    def _changed_part(self, *, report: EngineReport | None) -> list[str]:
        """The ``## What changed`` part: the report's sentences, or a fallback line."""
        changed = list(report.changed) if report is not None else []
        if changed:
            return ["## What changed", *changed, ""]
        return [
            "## What changed",
            "The engine left no report. The commits are listed under the details.",
            "",
        ]

    def _criteria_part(self, outcome: AttemptOutcome) -> list[str]:
        """The ``## Acceptance criteria`` part: each criterion with its evidence line."""
        if not outcome.evidence:
            return ["## Acceptance criteria", "The issue names no acceptance criteria.", ""]
        parts = ["## Acceptance criteria", ""]
        for item in outcome.evidence:
            box = "x" if item.ticked else " "
            parts.append(f"- [{box}] {item.n}. {item.text}")
            parts.append(f"      {item.evidence}")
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
        return ["## What happens next", "", _split_request(external_id), ""]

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
            f"- Made by: {self.engine_name}, {self.model}, session {self.session_id}.",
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

    def _changed_paths(self, branch: str) -> list[str]:
        """The files this delivery actually changed on its branch.

        The set of paths the branch adds over its merge-base with main, so
        the PR's details name the real files, not a guess. Falls back to
        empty when the range cannot be resolved (a local test worktree), so a
        delivery still opens rather than failing.
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            out = self._git("diff", "--name-only", f"{base}...{branch}").strip()
            return [line.strip() for line in out.splitlines() if line.strip()]
        except DeliveryError:
            return []

    def _git(self, *args: str) -> str:
        """Run git in the active working tree; stdout, or an error on failure.

        In worktree mode the active tree is the delivery's own worktree
        (ADR-DEV-020); otherwise it is the shared ``workspace``. Git's common
        object store and refs are shared across worktrees, so every operation
        the delivery needs (fetch, rebase, push, rev-parse, log) works from
        the worktree exactly as it does from the shared workspace.
        """
        return self._git_at(self._active_dir(), *args)

    @staticmethod
    def _git_at(cwd: pathlib.Path, *args: str) -> str:
        """Run git in a given working tree path; stdout, or an error on failure."""
        git_bin = DeliveryRunner._git_bin()
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git_bin, *args], cwd=cwd, capture_output=True, text=True, timeout=60, check=False
        )
        if done.returncode != 0:
            message = f"git {' '.join(args)} failed: {done.stderr.strip()[-200:]}"
            raise DeliveryError(message)
        return done.stdout

    def _active_dir(self) -> pathlib.Path:
        """The working tree a delivery's git and engine operations run in.

        In worktree mode that is the delivery's own worktree (the one
        ``_ensure_clean_workspace`` created); in the legacy single-workspace
        mode it is the shared ``workspace`` itself.
        """
        return self._active_worktree or self.workspace

    @staticmethod
    def _git_bin() -> str:
        """The git executable's absolute path (S607: no partial path)."""
        found = shutil.which("git")
        if not found:
            message = "git is not installed"
            raise DeliveryError(message)
        return found

    @staticmethod
    def _branch_for(task: Task, issue: dict[str, object]) -> str:
        """One branch per delivery, fixed for every attempt of the issue.

        The branch is ``devorg/<issue>-<slug>``, built from the issue's own
        short-name line (GIT-R1), or its title when there is none, so the
        branch names the issue it carries and reads as the work, not a
        meaningless suffix. The name is deterministic: every attempt of the
        same issue builds the identical branch (GIT-R2), so one issue has one
        branch and one pull request.
        """
        return delivery_branch(task.external_id or task.id, slug=_branch_slug(issue))


def make_policy() -> PolicyEngine:
    """A policy that lets a worker open a PR (the delivery's mandate)."""
    reason = "opening a PR is in the mandate"
    return PolicyEngine(
        version="1.0",
        rules=[Rule(CREATE_PR, "allow", roles=frozenset({"worker"}), reason=reason)],
    )


def delivery_branch(external_id: str, slug: str | None = None) -> str:
    """One branch per delivery: ``devorg/<issue>-<slug>`` (GIT-R1, GIT-E8).

    Shared by the runner (which creates the branch), the delivery entry
    (which names the branch in its durable lease) and the branch guard
    (which recognizes dev-org's own branches for push and delete), so the
    three never diverge (issue #168). The number is read from the external
    id, whatever prefix it carries; ``slug`` is the issue's short name or
    title (any ``None`` or empty slug becomes ``issue``, GIT-R1's empty
    result). The result always matches the pattern of GIT-E8.
    """
    number = _issue_number(external_id)
    return f"devorg/{number}-{issue_slug(slug or '')}"


def branch_for_pick(issue: object) -> str:
    """The one branch a picked issue's delivery lands on (GIT-R2, t-GH-501).

    The measure of a delivered PR needs the delivery's branch to find the PR
    on the gateway; naming that branch is shared with the runner so the two
    never diverge. Accepts any issue carrying ``external_id``, ``body`` and
    ``title`` in the shape the loop picks (a ``BoardIssue``); the slug is the
    same ``Short name:`` line or title the runner reads, and the number is the
    trailing number of the external id, so the branch matches the one the
    runner created however the id is written.
    """
    return delivery_branch(
        str(getattr(issue, "external_id", "") or ""),
        slug=_branch_slug(
            {
                "body": str(getattr(issue, "body", "") or ""),
                "title": str(getattr(issue, "title", "") or ""),
            }
        ),
    )


def _issue_number(external_id: str) -> str:
    """The issue's bare number, read from an id string of any prefix form.

    Accepts ``77``, ``GH-77`` and ``t-GH-77`` alike: the number is the only
    part programs read (GIT-R2), so the branch name is stable whichever of
    those forms the caller has in hand.
    """
    match = re.search(r"(\d+)\s*$", external_id)
    if match is None:
        message = f"no issue number in {external_id!r}; cannot name a delivery branch"
        raise DeliveryError(message)
    return match.group(1)


def _branch_slug(issue: dict[str, object]) -> str:
    """The slug the branch is made from: the issue's short-name line or title.

    GIT-R1: the slug comes from the issue's ``Short name: <words>`` line, or
    from its title when it has none. The parser is deliberately lenient for
    the slice; it reads a ``Short name:`` line wherever it stands and falls
    back to the title, so a body without the line still names its branch.
    """
    body = str(issue.get("body") or "")
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("short name:"):
            return stripped.split(":", 1)[1].strip()
    return str(issue.get("title") or "")


def issue_slug(raw: str) -> str:
    """The ``<slug>`` of a delivery branch, from the issue's short name or title.

    GIT-R1: lower-case the text, turn every run of characters outside a-z and
    0-9 into one hyphen, drop hyphens at both ends, keep the longest run of
    whole words that fits in 30 characters (a first word longer than that is
    cut at 30), and an empty result is ``issue``.
    """
    lowered = raw.lower()
    dashed = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if not dashed:
        return "issue"
    if len(dashed) <= _SLUG_LIMIT:
        return dashed
    first = dashed.split("-", 1)[0]
    if len(first) > _SLUG_LIMIT:
        return first[:_SLUG_LIMIT]
    # Keep the longest run of whole words that fits in 30 characters.
    words = dashed.split("-")
    kept: list[str] = []
    length = 0
    for word in words:
        extra = len(word) + (1 if kept else 0)
        if length + extra > _SLUG_LIMIT:
            break
        kept.append(word)
        length += extra
    return "-".join(kept)


def _worktree_entries(listed: str) -> list[dict[str, object]]:
    """Parse ``git worktree list --porcelain`` into one record per worktree.

    Each record carries the worktree's ``path``, the ``branch`` it checks out
    (``""`` when it stands detached, so it cannot hold a delivery branch), and
    two flags a delivery reads when deciding whether a worktree is safe to
    clear: ``locked`` (``git worktree lock`` -- the folder is in use by a live
    process and must not be touched) and ``prunable`` (the folder is gone and
    only a stale registry entry remains). Unrelated progress or data lines are
    ignored, so the parser is stable across git versions.
    """
    entries: list[dict[str, object]] = []
    current: dict[str, object] = {}
    for line in listed.splitlines():
        if line.startswith("worktree "):
            if current:
                entries.append(current)
            current = {
                "path": pathlib.Path(line[len("worktree ") :].strip()),
                "branch": "",
                "locked": False,
                "prunable": False,
            }
        elif line.startswith("branch "):
            current["branch"] = line[len("branch ") :].strip()
        elif line.startswith("locked"):
            current["locked"] = True
        elif line.startswith("prunable"):
            current["prunable"] = True
    if current:
        entries.append(current)
    return entries


def is_delivery_branch(name: str) -> bool:
    """Whether a branch name is one dev-org would have made (GIT-E8).

    The pattern ``devorg/([1-9][0-9]*)-([a-z0-9]+(-[a-z0-9]+)*)`` with the slug
    between 1 and 30 characters matches only dev-org's own delivery branches.
    A person's branch (``fix/13-decimals``), the generation-1 form
    (``devorg-t-GH-13-fix``), a zero-padded number (``devorg/013-...``) and a
    capitalised or underscored slug are all refused, so dev-org pushes to and
    deletes only a branch its own naming made (GIT-R2).
    """
    match = re.fullmatch(r"devorg/([1-9][0-9]*)-([a-z0-9]+(-[a-z0-9]+)*)", name)
    return bool(match) and 1 <= len(match.group(2)) <= _SLUG_LIMIT  # type: ignore[union-attr]


# -- the delivery commit message: trailers and the message table -------------

#: The keys dev-org writes on every delivery commit, in order (GIT-R7).
TRAILER_KEYS: tuple[str, ...] = ("Issue", "Attempt", "Engine", "Model", "Session")

#: The types the message table allows (committed.toml, script/imperative.py).
_ALLOWED_TYPES = frozenset(
    {"build", "chore", "ci", "docs", "feat", "fix", "perf", "refactor", "revert", "style", "test"}
)
#: The not-imperative vocabulary, from scripts/imperative.py (its source).
_IMP_VERBS = frozenset(  # "imperative verbs that happen to end like a past or a gerund"
    {
        "address",
        "bless",
        "bring",
        "cross",
        "discuss",
        "dismiss",
        "embed",
        "exceed",
        "express",
        "feed",
        "focus",
        "guess",
        "miss",
        "need",
        "pass",
        "ping",
        "press",
        "proceed",
        "process",
        "read",
        "ring",
        "seed",
        "shed",
        "sing",
        "speed",
        "spread",
        "string",
        "succeed",
        "toss",
    }
)
_IMP_PAST = frozenset(  # "irregular past tenses, which no ending gives away"
    {
        "began",
        "broke",
        "brought",
        "built",
        "came",
        "caught",
        "chose",
        "did",
        "drew",
        "fell",
        "found",
        "gave",
        "got",
        "grew",
        "held",
        "kept",
        "knew",
        "led",
        "left",
        "lost",
        "made",
        "met",
        "paid",
        "ran",
        "said",
        "saw",
        "sent",
        "showed",
        "sold",
        "spoke",
        "stood",
        "taught",
        "thought",
        "told",
        "took",
        "understood",
        "went",
        "won",
        "wrote",
    }
)
_IMP_PHRASES = frozenset(  # "words that open a phrase or a question, never an instruction"
    {
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "it",
        "there",
        "what",
        "which",
        "why",
        "how",
        "when",
        "where",
        "who",
        "whose",
    }
)
_NORWEGIAN = re.compile("[\u00e6\u00f8\u00e5\u00c6\u00d8\u00c5]")
_TYPE_RE = re.compile(r"^([a-z]+)(?:\([^)]*\))?!?: (.+)$")
_IDENTIFIER_RE = re.compile(r"#[0-9]+|\b(t-)?GH-[0-9]+\b")
_CLOSING_RE = re.compile(r"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\b:?\s+([\w.-]+/[\w.-]+)?#[0-9]+")
_TRAILER_LINE_RE = re.compile(r"^[A-Za-z-]+: ")
_CHANGELOG_RE = re.compile(r"^(changelog|changes|history|news)(\.[^/]*)?$", re.IGNORECASE)

#: The subject of the commit dev-org makes to take a hand changelog edit out of
#: its own delivery before the push (t-GH-868 AC2). A changelog converges on
#: main by the operator's hand (GIT-R25), so an engine's edit to one is removed
#: and restored to main's content with a commit naming why, and the changelog
#: check never refuses dev-org's own pull request.
_CHANGELOG_EXPUNGE_SUBJECT = "fix: Take the changelog hand edit back out before pushing"

#: The message table's stated limits (spec/surfaces/commits-and-pull-requests.md).
_SLUG_LIMIT = 30  # a branch slug, and a body-triggering change, are both 30
_SUBJECT_LIMIT = 72  # characters a subject may be at most
#: Folders a tool writes while it runs; dev-org takes them out of every delivery commit (issue #943).
NEVER_STAGED = (".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__")
_CACHE_FILTER = "git rm -r -q --cached --ignore-unmatch -- " + " ".join(
    f"'*{name}/*'" for name in NEVER_STAGED
)
_LINE_LIMIT = 100  # characters any line may be at most
_BODY_FIRST = 2  # the index where a message's body starts once subject and blank line are past
_BODY_LINES = 30  # a change this large must carry a body
_NUMSTAT_PARTS = 3  # git show --numstat prints "added\tdeleted\tpath"


def delivery_trailers(*, issue: str, attempt: str, engine: str, model: str, session: str) -> str:
    """The delivery trailers, in order, each once (GIT-R7).

    dev-org writes these from its own record onto the end of every delivery
    commit before the message check. ``issue`` is the bare number (written
    as ``#<n>``), ``attempt`` this run's identity, ``engine`` the engine's
    name from dev-org's settings or the log's started line, ``model``
    the engine's own word (``unknown`` when it said none), and ``session``
    the attempt's own session identity (dev-org's ``ses-`` form, GIT-R7).
    """
    return "\n".join(
        (
            f"Issue: #{issue}",
            f"Attempt: {attempt}",
            f"Engine: {engine}",
            f"Model: {model}",
            f"Session: {session}",
        )
    )


def apply_delivery_trailers(message: str, trailers: str) -> str:
    """Append the delivery trailers to a message, replacing same-key lines.

    dev-org writes the four trailer keys it owns (GIT-R7), replacing any
    lines the engine already wrote with those keys, so the engine's own
    subject and body are never edited. A line git would not read as a trailer
    (``Signed-off-by:`` is kept, not replaced because it is not one of the
    four keys) stays where it is, as the spec's message table allows.
    """
    lines = message.rstrip("\n").splitlines()
    if not lines:
        return trailers + "\n"
    owned = {key.lower() for key in TRAILER_KEYS}

    def _owned_trailer(line: str) -> bool:
        """Whether a line carries one of dev-org's four owned trailer keys."""
        if not _TRAILER_LINE_RE.match(line):
            return False
        return line.split(":", 1)[0].lower() in owned

    subject_and_body = [line for line in lines if not _owned_trailer(line)]
    # A repeat pass on a message that already carries the trailers leaves
    # their blank separator line behind; drop trailing blanks so the fresh
    # trailers get exactly one blank line, once (GIT-R7 is idempotent: the
    # record keeps the same four keys in the same order).
    while subject_and_body and not subject_and_body[-1].strip():
        subject_and_body.pop()
    return "\n".join(subject_and_body) + "\n\n" + trailers + "\n"


def _trailer_keys(message: str) -> list[str]:
    """The keys of the message's trailer block, top-down.

    A trailer block is the last paragraph, when that paragraph is made only
    of ``Token: value`` lines (git's own convention for reading trailers).
    The subject line (e.g. ``docs: Something``) lives in its own paragraph,
    so it is never read as a trailer. An empty turn returns an empty list.
    """
    blocks = [block for block in message.rstrip("\n").split("\n\n") if block.strip()]
    if not blocks:
        return []
    last = blocks[-1].splitlines()
    if not last or not all(_TRAILER_LINE_RE.match(line) for line in last):
        return []
    return [line.split(":", 1)[0] for line in last]


def _is_changelog_expunge(message: str) -> bool:
    """Whether a commit message is dev-org's own changelog revert (t-GH-868 AC2).

    The one changelog commit dev-org adds to take a hand edit back out is not a
    hand edit: it restores the changelog to main and says why. The changelog
    check (GIT-R25) holds no fault for that single commit, and only that one.
    """
    return message.strip().splitlines()[0:1] == [_CHANGELOG_EXPUNGE_SUBJECT]


def message_faults(
    message: str,
    *,
    changed_lines: int = 0,
    file_names: tuple[str, ...] = (),
) -> list[str]:
    """The rows of the machine message table a message violates, one string each.

    One entry per row that fails, in the order of the table, each a plain
    sentence a commit's writer can act on. Rows that only warn (long
    sentences) and facts a single message cannot carry (a merge's parents)
    are left out. ``changed_lines`` and ``file_names`` are the change's
    diff counts, so ``body_missing`` and ``changelog_edited`` can judge a
    commit against what it actually changed.
    """
    faults = _subject_faults(message)
    lines = message.strip("\n").splitlines()

    # closing_keyword: no line but the last may hold a closing word before an
    # issue number (the PR's own Closes line lives in the PR body, not here).
    if any(_CLOSING_RE.search(line) for line in lines[:-1]):
        faults.append("closing_keyword: Hold no closing word before an issue number.")
    # body_missing: a commit that changes more than 30 lines must carry a body.
    if changed_lines > _BODY_LINES and not _body(message):
        faults.append("body_missing: Have a body when it changes more than 30 lines.")
    # trailers
    if _trailer_keys(message)[: len(TRAILER_KEYS)] != list(TRAILER_KEYS):
        faults.append("trailers: End with the trailers Issue, Attempt, Engine, Model and Session, in order.")
    # changelog_edited
    if any(_CHANGELOG_RE.match(pathlib.PurePosixPath(name).name) for name in file_names):
        fault = "changelog_edited: Change no changelog file."
        if fault not in faults:
            faults.append(fault)
    return faults


def _subject_faults(message: str) -> list[str]:  # noqa: C901 - one branch per subject row of the message table
    """The subject rows of the message table (type through line length).

    Returns the faults and, from the shared subject parse, whatever the rest
    of the table still needs: the type match (which decides ``type`` and
    ``subject_capital``) and the body-aware flags that follow are all read
    off the same subject, so the parse lives here, once.
    """
    subject = message.strip("\n").splitlines()[0] if message.strip() else ""
    lines = message.strip("\n").splitlines()
    match = _TYPE_RE.match(subject)
    if match is None or match.group(1) not in _ALLOWED_TYPES:
        type_ok = False
        description = ""
    else:
        type_ok = True
        description = match.group(2)
    faults: list[str] = []

    if not type_ok:
        faults.append("type: Start with a type, a colon and one space.")
    if description and not description[0].isupper():
        faults.append("subject_capital: Start the subject with a capital letter, after the type.")
    if subject.rstrip().endswith("."):
        faults.append("subject_full_stop: Not end the first line with a full stop.")
    if len(subject.rstrip()) > _SUBJECT_LIMIT:
        faults.append("subject_too_long: Keep the first line at 72 characters or fewer.")
    if _imperative_offence(subject):
        faults.append(
            "not_imperative: Open the subject with an instruction, not a phrase, a past or a gerund."
        )
    if _NORWEGIAN.search(message):
        faults.append("not_english: Hold none of the letters English never needs.")
    if any(len(line) > _LINE_LIMIT for line in lines):
        faults.append("line_too_long: Keep every line at 100 characters or fewer.")
    lower = subject.lower()
    if lower.startswith(("fixup!", "squash!", "amend!", "wip")) or lower.rstrip().endswith("wip"):
        faults.append("fixup_or_wip: Be no fixup, squash, wip or merge commit.")
    if len(lines) >= _BODY_FIRST and lines[1].strip():
        faults.append("no_blank_line: Leave the first line's follower empty (a blank second line).")
    if description and _IDENTIFIER_RE.search(description):
        faults.append("identifier_in_subject: Keep identifiers out of the first line.")
    return faults


def _body(message: str) -> str:
    """The message's body: everything after the subject's blank line.

    The body is what stands between the blank line after the subject and the
    trailers (the message table's definition). A message with no blank second
    line, or with only trailers after it, has no body.
    """
    lines = message.strip("\n").splitlines()
    if len(lines) < _BODY_FIRST or lines[1].strip():
        return ""
    return "\n".join(lines[_BODY_FIRST:]).strip()


def _imperative_offence(subject: str) -> str | None:
    """Say what is wrong with a subject's first word, or nothing.

    The same test as scripts/imperative.py, the file that owns this rule and
    the vocabulary: a subject that opens a phrase, a past tense or a gerund
    does not complete "if applied, this commit will ...".
    """
    m = re.match(r"^(?:\w+(?:\([^)]*\))?!?:\s*)?(\w+)", subject)
    if not m:
        return None
    word = m.group(1).lower()
    if word in _IMP_VERBS:
        return None
    ends_past = word.endswith(("ing", "ed")) or (word.endswith("s") and not word.endswith("ss"))
    if word in _IMP_PHRASES or word in _IMP_PAST or ends_past:
        return word
    return None


def _numstat(output: str) -> tuple[int, list[str]]:
    r"""The diff's added+deleted lines and changed file names, from numstat.

    ``git show --numstat`` prints ``added\tdeleted\tpath`` per file and
    ``-`` for a binary file (counted as 0, per the message table). Returns
    the total line change and the file names, for the ``body_missing`` and
    ``changelog_edited`` rows.
    """
    changed = 0
    names: list[str] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < _NUMSTAT_PARTS:
            continue
        added, deleted, path = parts[0], parts[1], parts[2].strip()
        changed += sum(int(n) for n in (added, deleted) if n.isdigit())
        if path:
            names.append(path)
    return changed, names


def _usage_part(usage: object, name: str) -> int | None:
    """One integer part of an engine's usage report, ``None`` when it did not report it.

    A usage report that is missing, or that names the part as something other
    than a whole number, contributes nothing to the record (unknown, never 0).
    """
    if usage is None:
        return None
    value = getattr(usage, name, None)
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def new_attempt_id(task_id: str) -> str:
    """A fresh, distinct run identity for one attempt of a task (issue #193).

    Distinct from the task id and from any earlier attempt of the same issue
    (the random suffix is minted per run), so a retry or a restart each get
    their own stable identity and their own attributable history. The task
    prefix keeps the id readable in the work view and the transcript selector;
    the random part is what keeps it from ever colliding, even for two tasks
    with the same external issue number in different projects.
    """
    return f"a-{task_id}-{uuid.uuid4().hex[:10]}"


def pr_merged_event(
    *,
    pr: str,
    merged_by: str,
    rule: str,
    approved_by: tuple[str, ...] = (),
    status_only: bool = False,
) -> dict[str, object]:
    """The one ``pr.merged`` event a merge leaves (GIT-R17/R23).

    Names who merged, the rule that let it merge, and who approved the change
    -- the approving reviewers' logins when there are any, or ``status_only``
    when the merge rested on the checks alone (no independent review was
    required). ``who_merged`` short-circuits to ``dev-org`` so the record can
    never be read as a person's merge.
    """
    normalized = merged_by or DELIVERY_AUTHOR_NAME
    number = str(pr).removeprefix("GH-").removeprefix("#")
    # A PR number is an integer for the record, but a test double or a
    # non-numeric id is kept as-is rather than guessed at a number.
    if number.isdigit():
        recorded: object = int(number)
    else:
        recorded = number
    return {
        "pr": recorded,
        "merged_by": normalized,
        "rule": str(rule),
        "approved_by": [str(name) for name in approved_by] or (["status_only"] if status_only else []),
        "status_only": bool(status_only),
        "who": normalized,
    }


def review_mandate_amendment(
    reviews: Sequence[dict[str, object]],
    *,
    operator_login: str | None = None,
) -> str:
    """The mandate text a changes-requested review adds to the next attempt.

    GIT-R28: a review by the operator's login that requests changes starts a
    new attempt on the same branch with the review's text and line comments.
    The newest such review's body, and each of its line comments as
    ``<path>:<line> <comment>``, are appended to the delivery mandate so the
    engine answers the review on the same branch. Anything else -- no review,
    a review by someone else, or one that did not request changes -- amends
    nothing.
    """
    requested: list[dict[str, object]] = []
    for review in reviews:
        if str(review.get("state") or "").upper() != "CHANGES_REQUESTED":
            continue
        author = review.get("user")
        if operator_login is not None and str(author or "") != str(operator_login):
            continue
        requested.append(review)
    if not requested:
        return ""
    newest = requested[-1]
    lines = [str(newest.get("body") or "").strip()]
    comments = newest.get("line_comments")
    if isinstance(comments, list):
        for comment in comments:
            if not isinstance(comment, Mapping):
                continue
            path = str(comment.get("path") or "")
            line = comment.get("line")
            text = str(comment.get("body") or "").strip()
            if text:
                location = f"{path}:{line}" if path and line is not None else path or ""
                lines.append(f"- {location} {text}" if location else f"- {text}")
    return "\n".join(line for line in lines if line)


def _approval_names(approved_by: tuple[str, ...], *, status_only: bool) -> str:
    """Whose approval the merged comment names, in one quotable phrase.

    Approving logins are named as a comma-joined list; when the merge rested
    on the checks alone (no required review) the approval was ``status_only``;
    otherwise the change merged on a record with no approval to name.
    """
    if approved_by:
        return ", ".join(str(name) for name in approved_by)
    return "status_only" if status_only else "none"


def _verdicts_from_outcome(outcome: AttemptOutcome) -> tuple[CriterionVerdict, ...]:
    """The GIT-R14 verdicts of the one outcome record (GIT-R24).

    The record's evidence lines already carry the words that name a verdict
    (``Checked:``, ``Claimed:``, ``Not met:``, ``Unknown:``); this re-reads
    them into the verdict objects the merged comment and body tick want, so
    the tick and the comment derive from the same single record.
    """
    kinds = {
        "Checked:": VerdictKind.CHECKED,
        "Claimed:": VerdictKind.CLAIMED,
        "Not met:": VerdictKind.NOT_MET,
        "Unknown:": VerdictKind.UNKNOWN,
    }
    verdicts: list[CriterionVerdict] = []
    for item in outcome.evidence:
        kind = next((choice for prefix, choice in kinds.items() if item.evidence.startswith(prefix)), None)
        if kind is None:
            continue
        verdicts.append(CriterionVerdict(n=item.n, text=item.text, kind=kind, evidence=item.evidence))
    return tuple(verdicts)


#: The trace event types that open and close a delivery session, for the night
#: watch's stuck-kill decision (issue #529). A session is live between an
#: *opening* marker (the engine session actually started, or the loop picked
#: and is about to start it) and a *closing* marker (the turn ended, or the
#: deliver loop finished or gave the issue up for later). ``loop.failed`` is a
#: close: after an exception propagated out of the loop the treated issue is
#: no longer in flight, so the loop is between sessions.
_SESSION_OPEN_MARKERS = frozenset({"session.started", "loop.picked"})
_SESSION_CLOSE_MARKERS = frozenset({"session.ended", "loop.delivered", "loop.failed", "delivery.finished"})
_SESSION_MARKERS = _SESSION_OPEN_MARKERS | _SESSION_CLOSE_MARKERS


def _trace_tail_bytes(path: pathlib.Path) -> str:
    """The tail of a trace file, enough past sessions to decide liveness."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 64 * 1024))
            return handle.read()
    except OSError:
        return ""


def _newest_lifecycle_marker(trace: pathlib.Path) -> dict[str, object] | None:
    """The newest session open/close marker in a trace, or None when none exists.

    Only lifecycle markers (``session.started``/``loop.picked`` and their
    closers) participate, so unrelated progress events never obscure whether a
    delivery is in flight. The newest is decided by the marker's own
    ``occurred_at``, with the line's position as the tiebreak within one
    second, so a recently written marker never loses to an older one with an
    imprecise timestamp; ties resolve to the later (physically newer) line.
    Returns a dict naming the newest marker's event type, task id, attempt id,
    and its occurred-at epoch; None when the trace is unreadable or records no
    lifecycle marker at all.
    """
    newest: dict[str, object] | None = None
    newest_epoch = -1
    newest_line = -1
    for line_no, raw in enumerate(_trace_tail_bytes(trace).splitlines()):
        record = json.loads(raw) if raw.strip().startswith("{") else None
        if not isinstance(record, dict):
            continue
        event_type = record.get("event_type")
        if event_type not in _SESSION_MARKERS:
            continue
        epoch = _occurred_epoch(record.get("occurred_at"))
        if epoch < newest_epoch or (epoch == newest_epoch and line_no <= newest_line):
            continue
        newest_epoch = epoch
        newest_line = line_no
        newest = {
            "event_type": event_type,
            "task_id": str(record.get("task_id") or ""),
            "attempt_id": str(record.get("attempt_id") or ""),
            "occurred_epoch": epoch,
        }
    return newest


def _occurred_epoch(value: object) -> int:
    """A trace timestamp as a Unix epoch, or 0 when it cannot be parsed."""
    if not isinstance(value, str) or not value:
        return 0
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return 0


def live_engine_session_from_trace(trace: pathlib.Path | str) -> dict[str, object] | None:
    """The live engine session the trace records, or None when none is open.

    The night watch's stuck-kill decision (issue #529): a loop is *busy* when
    the trace's newest lifecycle marker opens a session (``session.started``,
    ``loop.picked``) that a later closing marker (``session.ended``,
    ``loop.delivered``, ``loop.failed``, ``delivery.finished``) has not put to
    rest. The engine can sit in one long model request without journaling
    progress for longer than the watch's stuck window, and it may run as a
    separate process the watch's process pattern misses; the trace — the
    engine's own recorded work — is therefore the authoritative signal. Only a
    loop the trace shows with *no* session at all is genuinely hung and safe to
    take down (issue #486).

    Returns None when no session is open (the loop is idle, or hung with
    nothing in flight) or the trace is unreadable/empty; the caller then falls
    back to its process guard. Otherwise returns the open session's task id,
    attempt id, start epoch, and opening marker, so the caller can log
    ``wait (live session N)`` and know *which* delivery is keeping the loop
    alive.
    """
    marker = _newest_lifecycle_marker(pathlib.Path(trace))
    if marker is None or marker["event_type"] in _SESSION_CLOSE_MARKERS:
        return None  # the newest marker closed a session, or there is none
    return {
        "task_id": marker["task_id"],
        "attempt_id": marker["attempt_id"],
        "started_epoch": marker["occurred_epoch"],
        "marker": marker["event_type"],
    }


def _split_request(external_id: str) -> str:
    """The request, in a partial PR, to split the oversized issue.

    A budget expiry means the issue was too large for one run: the work is
    carried but not finished. The draft PR asks a human to split the issue
    into smaller, independently deliverable pieces and re-deliver each, so
    the partial work is not merged by accident and the follow-up is concrete.
    """
    return (
        f"The delivery ran out of time before {external_id} was complete. "
        f"Please split {external_id} into smaller, independently deliverable "
        "pieces, then re-deliver each one."
    )


def _issue_labels(issue: dict[str, object]) -> list[str]:
    """The issue's labels, whatever shape the board stores them in.

    Used to decide the change's risk class (issue #262) from the issue's own
    labels, alongside the branch's changed paths. A board that stores no
    labels, or stores them as a set rather than a list, still yields a plain
    list of names (empty when there are none).
    """
    labels = issue.get("labels")
    if isinstance(labels, (list, tuple, set, frozenset)):
        return [str(label) for label in labels]
    return []


def _why(issue: dict[str, object]) -> str:
    """The delivery's intent, from the issue's own mandate.

    The issue body is the client's stated desire; the first meaningful
    paragraph is the why. HTML comments (such as the ``dev-org-bootstrap``
    marker) and blank lines are skipped, so the actual mandate is shown,
    never a comment or nothing. Two issue-writing conventions are handled
    explicitly so the intent survives them: a body that begins with slice
    metadata (``Part of epic #N`` / ``Short name: ...`` on their own lines,
    as the epic's split issues carry) skips those lines instead of showing
    them as the why; and when the body has a ``## Why`` heading, the first
    paragraph under it is the intent, even when the heading sits below a
    metadata block. A body with no meaningful paragraph falls back to the
    title, never to an invented reason.
    """
    body = str(issue.get("body") or "").strip()
    if not body:
        return str(issue.get("title") or "Deliver the requested change.")

    paragraphs = body.split("\n\n")
    # The intent under an explicit "## Why" heading wins: scan forward from
    # that heading and use the first real paragraph before the next section.
    for index, paragraph in enumerate(paragraphs):
        if _strip_comments(paragraph).strip().lower().startswith("## why"):
            for later in paragraphs[index + 1 :]:
                if _is_section(later):
                    break
                candidate = _real_why_text(later)
                if candidate:
                    return candidate
    # No heading: the first real paragraph that mentions the work is it,
    # skipping the slice metadata that opens split issues.
    for paragraph in paragraphs:
        candidate = _real_why_text(paragraph)
        if candidate:
            return candidate
    return str(issue.get("title") or "Deliver the requested change.")


def _real_why_text(paragraph: str) -> str:
    """The mandate text a paragraph carries, or empty for metadata/sections.

    A line names the project only when it is a plain sentence: the slice
    header (``Part of epic #N``), the ``Short name`` line, and section
    headings say nothing about the change itself, so they are skipped.
    """
    meaningful = [
        line.strip()
        for line in _strip_comments(paragraph).strip().splitlines()
        if line.strip()
        and not line.strip().startswith("#")
        and not line.strip().lower().startswith("part of epic")
        and not line.strip().lower().startswith("short name")
    ]
    return " ".join(meaningful).strip()


def _is_section(paragraph: str) -> bool:
    """Whether a paragraph is a markdown heading (a section boundary)."""
    return _strip_comments(paragraph).strip().startswith("#")


def _strip_comments(paragraph: str) -> str:
    """Remove HTML comments (``<!-- ... -->``) from a paragraph."""
    cleaned = paragraph
    while "<!--" in cleaned and "-->" in cleaned:
        start = cleaned.index("<!--")
        end = cleaned.index("-->", start) + 3
        cleaned = cleaned[:start] + cleaned[end:]
    return cleaned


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
    if outcome.kind == OUTCOME_PARTIAL:
        return f"Needs you: a split. Read the proposal on #{number}, then: dev-org approve {number}."
    if outcome.kind == OUTCOME_STOPPED:
        return f"Needs you: stopped. Fix it, then: dev-org deliver {number}."
    return "Needs you: nothing. The checks here failed; the change is not ready."


def _written_line(now: datetime, *, checks_passed: bool, checks_ran: bool) -> str:
    """The third opening line: when the body was written (GIT-R12).

    The line gives the day and the minute in the operator's zone, and what
    had happened by then, so a stale body says its own age. When no check
    has run yet the line says so (``before the checks here ran``), and the
    checks' own result writes the line again.
    """
    local = now.astimezone(_OSLO_TZ)
    zone = "CEST" if local.dst() else "CET"
    day = f"{local.day} {local.strftime('%b')}"
    minute = local.strftime("%H:%M")
    if not checks_ran:
        when = "before the checks here ran"
    elif checks_passed:
        when = "after the local checks passed"
    else:
        when = "after the local checks failed"
    return f"Written by dev-org on {day} at {minute} {zone}, {when}."


def _intent_fallback(title: str) -> str:
    """The Intent part when the engine left no report (GIT-R13).

    The issue's title stands in the engine's place, cut with ``…`` so the
    line fits a phone, and the part says plainly that the engine left no
    report rather than inventing an intent.
    """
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
    if not isinstance(raw, list) or not raw:
        return "Local checks: not run."
    lines: list[str] = []
    elapsed_s: int | None = None
    for item in raw:
        if not isinstance(item, dict):
            continue
        command = str(item.get("command") or "")
        status = "passed" if item.get("passed") else "FAILED"
        elapsed = item.get("elapsed_s")
        if isinstance(elapsed, int) and elapsed >= 0:
            elapsed_s = elapsed
            lines.append(f"- Local checks at {verified_head[:7]}: `{command}`: {status} ({elapsed}s).")
        else:
            lines.append(f"- Local checks at {verified_head[:7]}: `{command}`: {status}.")
    budget = verification.get("budget_s")
    tail_raw = raw[0].get("tail") if raw and isinstance(raw[0], dict) else None
    if isinstance(tail_raw, list) and tail_raw:
        # The checks' own output goes in a code block: its lines end anywhere,
        # and as plain text they broke the body's own line rule, so a draft
        # whose checks failed was refused before it could open (14 December).
        lines.extend(["", "```text", *(f"{line!s}" for line in tail_raw), "```", ""])
    if budget:
        measured = f" This run measured {elapsed_s}s." if elapsed_s is not None else ""
        lines.append(f"Verification bound: {budget}s (derived from the suite's measured duration).{measured}")
    return "\n".join(lines)


def _part_of_line(external_id: str) -> str:
    """The last line of a body that does not close its issue (GIT-R16).

    A draft that ended "it does not close" would still close the issue on
    merge, because GitHub ignores the "not"; the ``Part of`` form carries
    no closing word at all.
    """
    number = external_id.removeprefix("GH-").removeprefix("#")
    # The pull request rules accept the line only as it stands: "Part of #N"
    # and nothing after it. With ", which stays open." added, every draft was
    # refused from 13 December, when dev-org began checking its own bodies.
    return f"This change does not finish the issue, which stays open.\n\nPart of #{number}"


def _added_ranges(diff: str) -> list[tuple[int, int]]:
    """The new-file line ranges a ``--unified=0`` diff adds or changes."""
    ranges: list[tuple[int, int]] = []
    for match in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        if count:
            ranges.append((start, start + count - 1))
    return ranges


def _test_line_range(path: pathlib.Path, test_name: str) -> tuple[int, int] | None:
    """The line range of one test function in ``path``, or None if absent.

    For a Python file the range is the function's own lines, read with the
    AST. For any other file it is the line that names the test and the
    lines indented under it. A test the branch does not contain has no
    range, and so cannot have been changed on the branch.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if path.suffix == ".py":
        try:
            tree = ast.parse("\n".join(lines))
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == test_name:
                    return (node.lineno, node.end_lineno or node.lineno)
            return None
    return _text_test_range(lines, test_name)


def _text_test_range(lines: list[str], test_name: str) -> tuple[int, int] | None:
    """The named test's lines in a non-Python file, by its indented block."""
    for index, line in enumerate(lines):
        if test_name not in line:
            continue
        indent = len(line) - len(line.lstrip())
        end = index + 1
        while end < len(lines):
            following = lines[end]
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            end += 1
        return (index + 1, end)
    return None


__all__ = [
    "LABEL_NEEDS_SPLIT",
    "LABEL_PARTIAL",
    "TRAILER_KEYS",
    "VERIFY_BUDGET_S",
    "DeliveryError",
    "DeliveryGateway",
    "DeliveryRunner",
    "EngineAdapter",
    "IssueLabelGateway",
    "MergedGateway",
    "PartialReleaseGateway",
    "PrDraftGateway",
    "apply_delivery_trailers",
    "default_worktrees_root",
    "delivery_branch",
    "delivery_identity",
    "delivery_trailers",
    "is_delivery_branch",
    "issue_slug",
    "make_policy",
    "message_faults",
    "new_attempt_id",
    "pr_merged_event",
    "review_mandate_amendment",
]
