"""The older board pass of ``dev-org audit --repair``: six classes found, the fixable repaired (GH-578).

Plain ``dev-org audit`` now finds the four faults of BOARD-R51 (issue #6775);
this pass runs when ``--repair`` is given, and lends its board reads to them.

The board's keepers repair by round and by habit; this is the one
always-on pass that audits the whole board against itself: bodies failing the
slice grammar, dead holds (an open PR or branch on a closed issue), issues
completed in the trace but still open, issues the loop would pick yet showing
no trace activity past the bound, dependencies that reopened, and a
fresh-view/loop divergence on eligibility. It is read-only-first: ``dev-org
audit`` lists every finding machine-readably and writes nothing to the board.

``dev-org audit --repair`` additionally repairs the mechanically fixable
classes — a body whose only fault is an empty ``## Depends on`` the body
declares nowhere gets that list appended exactly as a split writes it, and a
dead hold's pull request is closed and its branch deleted — each repair
journaled as an event. Everything needing a human decision is left with a
comment, never guessed. Repair never touches a live delivery's work, never
touches protected class or operator-owned issues without flagging, and can be
run repeatedly with the same result.

The findings feed the health report (issue #542) and the outside check every two hours.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.watch import audit_door as audit_core
from dev_org.entries.cli import cli_shell
from dev_org.entries.cli.cli_shell import unreachable
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records import trace as follow_trace
from dev_org.service import settings
from dev_org.service.hosts import board_wiring, gh_app_run, workspace_wiring

if TYPE_CHECKING:
    import argparse

    from dev_org.core.observe.watch.audit_door import BoardIssue

#: The GitHub repository the command reads, as the other board commands do.
_REPO_DEFAULT = "roykollensvendsen/dev-org"

#: The delivery-process tags that name a live issue, the same the night watch
#: and ``commands/health`` use to tell a live session from an aborted one.
_LIVE_FOLLOW = re.compile(r"dev-org follow \S* --cursor devorg-t-GH-(\d+)")
_LIVE_TMUX = re.compile(r"DEV-ORG t-GH-(\d+)")


def repo_of(args: argparse.Namespace) -> str:
    """The board repo, from ``--repo`` or the default."""
    return str(getattr(args, "repo", _REPO_DEFAULT))


def audit(args: argparse.Namespace) -> int:
    """Run one audit pass over the board; with ``--repair``, repair the fixable.

    ``dev-org audit`` reads the board, the open pull requests, the durable log
    and the process table and lists every consistency class read-only. It
    writes nothing without ``--repair``. ``--json`` prints the findings as
    JSON. ``--repair`` applies the mechanically fixable repairs (grammar-safe
    only; dead holds closed), journals each repair as an event, and leaves a
    comment on anything that needs a decision.
    """
    repo = repo_of(args)
    repair_on = bool(getattr(args, "repair", False))
    as_json = bool(getattr(args, "json", False))
    source = _source(repo)
    try:
        findings = audit_core.audit(source)
    except Exception as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step="install gh and authenticate, or read the board with --repo local:<dir>",
        ) from error
    repaired: list[audit_core.AuditFinding] = []
    events: list[tuple[str, dict[str, object]]] = []

    def sink(event_type: str, payload: dict[str, object]) -> None:
        events.append((event_type, payload))

    if repair_on:
        try:
            repaired = audit_core.repair(findings, source, _repairer(repo), on_event=sink)
        except Exception as error:
            raise cli_shell.failed(
                "the repairs could not be applied",
                why=str(error),
                next_step="check the board credentials and run dev-org audit again",
            ) from error
    _report(findings, as_json=as_json, repaired=repaired, events=events)
    return 0


def _source(repo: str) -> audit_core.AuditSource:
    """The audit's real source: the board, the PRs, the trace, the process table.

    A local board (``repo`` starting ``local:``) reads the file adapter's own
    issue store; otherwise the read is over ``gh``. Each read is best-effort:
    a failed read contributes nothing, so the audit degrades to the classes it
    can still see rather than failing the pass.
    """
    if repo.startswith("local:"):
        return _LocalAuditSource(repo.removeprefix("local:"))
    return _GhAuditSource(repo)


def board_source(repo: str) -> audit_core.AuditSource:
    """The same reads, for the four-fault pass of plain ``dev-org audit`` (issue #6775)."""
    return _source(repo)


def _live_issues() -> set[str]:
    """The GH numbers a live delivery process is working on, or empty.

    A ``follow`` process carrying its cursor on ``devorg-t-GH-<n>``, or a
    tmux/engine process naming ``t-GH-<n>``. A process table that cannot be
    read yields empty, so nothing is counted live it cannot be sure of.
    """
    ps = shutil.which("ps")
    if ps is None:
        return set()
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own arguments
            [ps, "-eo", "args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return set()
    found: set[str] = set()
    for line in probe.stdout.splitlines():
        match = _LIVE_FOLLOW.search(line)
        if match is not None:
            found.add(match.group(1))
        match = _LIVE_TMUX.search(line)
        if match is not None:
            found.add(match.group(1))
    return found


def _trace_rows() -> list[audit_core.TraceRow]:
    """The durable-log work rows the audit reads, or [] when the trace is absent.

    Reads the same ``follow.jsonl`` the watch and ``health`` read, into an
    in-memory store, and takes each row's issue, status and newest event's
    time. An unreadable or absent trace yields no rows, never a fabricated
    answer.
    """
    store = InMemoryStore()
    follow_trace.load_trace(settings.CONFIG_DIR / "follow.jsonl", store)
    rows = workspace_wiring.work_rows(store, datetime.now(UTC))
    result: list[audit_core.TraceRow] = []
    for record in rows:
        number = str(record.get("external_id") or "")
        if not number:
            continue
        updated = record.get("data_updated_at")
        last: float | None = None
        if isinstance(updated, str):
            try:
                moment = datetime.fromisoformat(updated)
            except ValueError:
                moment = None
            if moment is not None:
                last = moment.astimezone(UTC).timestamp()
        result.append(
            audit_core.TraceRow(
                number=number,
                status=str(record.get("status") or ""),
                last_ts=last,
            )
        )
    return result


# ---------------------------------------------------------------------------
# The gh-backed source (production).
# ---------------------------------------------------------------------------


class _GhAuditSource:
    """The audit source over the live GitHub board and the durable log."""

    def __init__(self, repo: str) -> None:
        self.repo = repo

    def open_issues(self) -> list[BoardIssue]:
        return board_wiring.fetch_open_issues(self.repo)

    def open_holds(self) -> list[audit_core.OpenHold]:
        try:
            prs = _gh_open_prs(self.repo)
            branches = workspace_wiring.delivery_branches(self.repo)
        except Exception:  # noqa: BLE001 - a broken PR source is best-effort, not fatal
            return []
        holds: list[audit_core.OpenHold] = []
        seen_branches: set[str] = set()
        for pr in prs:
            branch = str(pr.get("branch") or "")
            issue = board_wiring.branch_issue_number(branch)
            if not issue:
                continue
            seen_branches.add(branch)
            holds.append(audit_core.OpenHold(pr=str(pr.get("number") or ""), branch=branch, issue=issue))
        # A delivery branch with no open PR is also a hold: it takes files but
        # nobody can merge it.
        for branch in branches:
            if branch in seen_branches or workspace_wiring.branch_has_pr(branch):
                continue
            issue = board_wiring.branch_issue_number(branch)
            if issue:
                holds.append(audit_core.OpenHold(pr="", branch=branch, issue=issue))
        return holds

    def closed_issue_numbers(self) -> set[str]:
        return _gh_closed_issue_numbers(self.repo)

    def trace(self) -> list[audit_core.TraceRow]:
        return _trace_rows()

    def live_issues(self) -> set[str]:
        return _live_issues()


def _gh_open_prs(repo: str) -> list[dict[str, object]]:
    """Every open pull request with its head branch, or empty on failure."""
    gh = shutil.which("gh")
    if gh is None:
        return []
    probe = gh_app_run.run_gh(
        [gh, "pr", "list", "-R", repo, "--state", "open", "--limit", "500", "--json", "number,headRefName"],
        repo=repo,
    )
    if probe.returncode != 0:
        return []
    try:
        prs = json.loads(probe.stdout)
    except ValueError:
        return []
    return [
        {"number": str(pr.get("number") or ""), "branch": str(pr.get("headRefName") or "")}
        for pr in prs
        if isinstance(pr, dict)
    ]


def _gh_closed_issue_numbers(repo: str) -> set[str]:
    """The board issue numbers that are closed, or empty on failure."""
    gh = shutil.which("gh")
    if gh is None:
        return set()
    probe = gh_app_run.run_gh(
        [gh, "issue", "list", "-R", repo, "--state", "closed", "--limit", "500", "--json", "number"],
        repo=repo,
    )
    if probe.returncode != 0:
        return set()
    try:
        issues = json.loads(probe.stdout)
    except ValueError:
        return set()
    return {str(i.get("number")) for i in issues if isinstance(i, dict) and i.get("number")}


# ---------------------------------------------------------------------------
# The file-board source (tests and local development).
# ---------------------------------------------------------------------------


class _LocalAuditSource:
    """The audit source over a local file board (``--repo local:<dir>``)."""

    def __init__(self, directory: str) -> None:
        self.directory = directory

    def open_issues(self) -> list[BoardIssue]:
        return board_wiring.fetch_local_issues(self.directory)

    def open_holds(self) -> list[audit_core.OpenHold]:
        # A local board has no pull requests or remote branches to hold files.
        return []

    def closed_issue_numbers(self) -> set[str]:
        board = workspace_wiring.board_folder(self.directory)
        open_numbers = {str(issue.external_id) for issue in self.open_issues()}
        try:
            changes = board.fetch_changes()
        except Exception:  # noqa: BLE001 - best-effort, not fatal
            return set()
        return {str(raw.get("external_id")) for raw in changes} - open_numbers

    def trace(self) -> list[audit_core.TraceRow]:
        return _trace_rows()

    def live_issues(self) -> set[str]:
        return _live_issues()


# ---------------------------------------------------------------------------
# The repairer (writes to the board, gh-backed).
# ---------------------------------------------------------------------------


class _Repairer:
    """Apply a mechanically fixable repair through gh, never guessing content."""

    def __init__(self, repo: str) -> None:
        self.repo = repo

    def _gh(self) -> str:
        found = shutil.which("gh")
        if not found:
            raise cli_shell.failed(
                "gh is not installed",
                why="a repair needs the authenticated GitHub CLI",
                next_step="install gh and authenticate, then run dev-org audit --repair",
            )
        return found

    def append_empty_depends(self, issue: str) -> None:
        """Append ``## Depends on`` + ``- nothing`` to an issue with none declared.

        Reads the current body; when it already carries ``## Depends on`` the
        repair is a no-op (idempotent). Adding ``- nothing`` writes no invented
        dependency — it is the grammar's own empty-depends marker, the same the
        slice splitter appends to a body that declares none.
        """
        gh = self._gh()
        probe = gh_app_run.run_gh(
            [gh, "issue", "view", issue, "-R", self.repo, "--json", "body"], repo=self.repo
        )
        if probe.returncode != 0:
            return
        try:
            body = str(json.loads(probe.stdout).get("body") or "")
        except ValueError, AttributeError:
            return
        if "## Depends on" in body:
            return  # idempotent: already present, nothing to fix
        new_body = body.rstrip("\n") + "\n## Depends on\n\n- nothing\n"
        gh_app_run.run_gh([gh, "issue", "edit", issue, "-R", self.repo, "--body", new_body], repo=self.repo)

    def close_hold(self, pr: str, branch: str) -> None:
        """Close a dead pull request and delete its delivery branch."""
        gh = self._gh()
        if pr:
            gh_app_run.run_gh([gh, "pr", "close", pr, "-R", self.repo], repo=self.repo)
        if branch:
            # Best-effort branch deletion; the audit only ever names dev-org's
            # own delivery branches (GIT-R2), so this cannot touch a person's.
            workspace_wiring.discard_branch(self.repo, branch)

    def comment(self, issue: str, body: str) -> None:
        """Leave a comment on an issue, for a reading human."""
        gh = self._gh()
        gh_app_run.run_gh([gh, "issue", "comment", issue, "-R", self.repo, "--body", body], repo=self.repo)


def _repairer(repo: str) -> audit_core.AuditRepairer:
    """The repairer for a live GitHub board; a local board cannot be repaired."""
    if repo.startswith("local:"):
        raise cli_shell.failed(
            "--repair is unavailable on a local board",
            why="a local file board has no GitHub pull requests to close",
            next_step="run dev-org audit --repair against the live board",
        )
    return _Repairer(repo)


# ---------------------------------------------------------------------------
# The report.
# ---------------------------------------------------------------------------


def _report(
    findings: list[audit_core.AuditFinding],
    *,
    as_json: bool,
    repaired: list[audit_core.AuditFinding],
    events: list[tuple[str, dict[str, object]]],
) -> None:
    """Print the findings, machine-readable as JSON or as one line per class."""
    if as_json:
        cli_shell.json_result(_as_json(findings, repaired, events))
        return
    for kind in audit_core.KINDS:
        _print_class(kind, [finding for finding in findings if finding.kind == kind])
    cli_shell.result(_total_line(len(findings)))
    for event_type, _ in events:
        cli_shell.result(f"  audit event: {event_type}")


def _as_json(
    findings: list[audit_core.AuditFinding],
    repaired: list[audit_core.AuditFinding],
    events: list[tuple[str, dict[str, object]]],
) -> dict[str, object]:
    """The whole answer as one JSON object."""
    return {
        "scanned_classes": list(audit_core.KINDS),
        "findings": [
            {
                "kind": finding.kind,
                "issue": finding.issue,
                "detail": finding.detail,
                "plan": finding.plan,
            }
            for finding in findings
        ],
        "repaired": [{"kind": f.kind, "issue": f.issue, "plan": f.plan} for f in repaired],
        "events": [{"type": t, **p} for t, p in events],
    }


def _print_class(kind: str, findings: list[audit_core.AuditFinding]) -> None:
    """Print one class: its count, or none, and a line for each finding in it."""
    cli_shell.result(f"{kind:14} {len(findings) or 'none'}")
    for finding in findings:
        cli_shell.result(_finding_line(finding))


def _finding_line(finding: audit_core.AuditFinding) -> str:
    """One finding: where it is, what is wrong, and what a repair would do."""
    where = f"#{finding.issue}" if finding.issue is not None else "board"
    plan = f"  [--repair: {finding.plan}]" if finding.plan else ""
    return f"  {where}  {finding.detail}{plan}"


def _total_line(total: int) -> str:
    """The closing sentence with the number of findings."""
    if not total:
        return "dev-org audit: no inconsistencies."
    noun = "inconsistency" if total == 1 else "inconsistencies"
    return f"dev-org audit: {total} {noun}."


__all__ = ["audit", "board_source", "repo_of"]
