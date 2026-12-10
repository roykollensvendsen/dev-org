"""The ``issue-check`` command: validate a body against the slice grammar.

The slice grammar is enforced today only in the negative: the loop's
``pick`` refuses a body that breaks it, while nothing says so when a body is
created or edited, so a broken body is born telling nobody and stalls the
queue (t-GH-566). This command closes that writer's hole: it reads one body
— a live issue, a file, or every open issue — and reports the grammar
faults with the same words the loop's selection uses, then exits non-zero
when the body is not grammar-valid. It is read-only: nothing here writes to
the board.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.cli_shell import issue_arg, json_result, unreachable
from dev_org.core.board import (
    BoardIssue,
    dependency_states,
    parse_blocked_by,
    read_slice,
)
from dev_org.core.delivery import DeliveryError
from dev_org.core.slice_parser import ParsedSlice, parse_issue

if TYPE_CHECKING:
    import argparse


#: One grammar report: provenance, the verdict, and the faults and notes of
#: BOARD-R6, each as ``{"code", "words"}`` in table order, ready for ``--json``.
_Report = dict[str, object]


#: The fault codes whose evidence is a label or a board fact, never the body
#: itself. For ``--file`` a body is validated before it is an issue, so there
#: is no label or board to judge these from; they would otherwise fire on an
#: otherwise valid body and stop a new issue from ever being proven valid
#: before it is created (t-GH-566). The board-dependent codes (``bad_epic``,
#: ``bad_depends``, ``circle``) cannot fire without the board facts at all.
#: ``--file`` reports only the faults a bare body can prove.
_CONTEXT_CODES = frozenset({"no_type", "no_priority", "bad_epic", "bad_depends", "circle"})


def _gh() -> str:
    """The gh executable's absolute path (S607: no partial path)."""
    found = shutil.which("gh")
    if not found:
        raise DeliveryError("gh is not installed")
    return found


def _faults(parsed: ParsedSlice) -> list[dict[str, str]]:
    """A body's grammar faults as ``{"code", "words"}`` in the order of BOARD-R6."""
    return [{"code": fault.code, "words": fault.words} for fault in parsed.faults]


def _fault_list(stored: object) -> list[dict[str, str]]:
    """The faults field of a report, narrowed from its ``--json``-ready storage."""
    faults = stored if isinstance(stored, list) else []
    return [item for item in faults if isinstance(item, dict)]


def _body_valid(body: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Faults and notes a bare body can prove.

    Context-dependent codes (type, priority, epic, circles) are left out: a
    body has no labels, and the writer's ``--file`` check happens before the
    board knows the issue. The body-level notes (``criteria_count``,
    ``too_many_files``) are reported too; they never hold a body back.
    """
    parsed = parse_issue(body, title="")
    faults = [fault for fault in _faults(parsed) if fault["code"] not in _CONTEXT_CODES]
    notes = [{"code": note.code, "words": note.words} for note in parsed.notes]
    return faults, notes


def _one_report(
    peer_view: list[BoardIssue],
    issue: BoardIssue,
    *,
    title: str,
) -> _Report:
    """One issue's grammar report: valid and faults, in the loop's own words.

    ``peer_view`` is the other open issues the parser needs to judge
    ``bad_epic``, ``bad_depends`` and ``circle`` from the board — exactly the
    view the loop's ``pick`` feeds ``slice_reasons``, so a body the loop
    refuses is named here with the same words before it ever reaches the
    board (t-GH-566).
    """
    parsed = read_slice(issue, peer_view)
    faults = _faults(parsed)
    notes = [{"code": note.code, "words": note.words} for note in parsed.notes]
    return {
        "external_id": issue.external_id,
        "title": issue.title or title,
        "valid": not faults,
        "faults": faults,
        "notes": notes,
    }


def _print_one(report: _Report) -> None:
    """One human-readable report: valid, or the faults as the loop words them."""
    if report["valid"]:
        print(  # noqa: T201 - the shell prints
            f"dev-org issue-check: {report['source']}: body follows the slice grammar"
        )
        return
    print(  # noqa: T201 - the shell prints
        f"dev-org issue-check: {report['source']} is not grammar-valid:"
    )
    for fault in _fault_list(report["faults"]):
        print(f"  {fault['words']}")  # noqa: T201 - the shell prints


def issue_check(args: argparse.Namespace) -> int:
    """Report the slice-grammar faults of one body before it enters the board.

    ``dev-org issue-check <n>`` reads one issue and reports the grammar
    faults its body carries, with the same words as the loop's selection
    (``slice_reasons``), so a body the loop would refuse is named before it
    is created. ``dev-org issue-check --file <path>`` validates a body from a
    file the same way, judging only the faults a bare body can prove.
    ``--all`` scans every open issue and lists the grammar-broken ones, so
    the watch and the org-tilsyn can sweep the historical tail (2026-12-09:
    86 of 102 failed) and a new issue is proven valid before it is created.
    ``--json`` prints the report as one object on stdout. It exits non-zero
    when the body is not grammar-valid, and never writes to the board.
    """
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    as_json = bool(getattr(args, "json", False))
    path = getattr(args, "file", None)
    if path:
        return _check_file(str(path), as_json=as_json)
    if getattr(args, "all", False):
        return _check_all(repo, as_json=as_json)
    number = str(issue_arg(getattr(args, "issue", "") or None, command="issue-check"))
    return _check_one(repo, number, as_json=as_json)


def _check_file(path: str, *, as_json: bool) -> int:
    """One body from a file, judged by the faults a bare body can prove."""
    source = f"file:{path}"
    try:
        body = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise unreachable(
            "the body file cannot be read",
            why=str(error),
            next_step="dev-org issue-check --file <path>",
        ) from error
    faults, notes = _body_valid(body)
    report: _Report = {
        "source": source,
        "valid": not faults,
        "faults": faults,
        "notes": notes,
    }
    if as_json:
        json_result(report)
    else:
        _print_one(report)
    return 0 if not faults else 1


def _check_all(repo: str, *, as_json: bool) -> int:
    """Every open issue, listing the grammar-broken ones for a sweep."""
    try:
        peer_view = _read_open_issues(repo)
    except DeliveryError as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step="dev-org issue-check --all",
        ) from error
    reports = [
        _one_report(
            [other for other in peer_view if other.external_id != issue.external_id],
            issue,
            title=str(issue.title or ""),
        )
        for issue in peer_view
    ]
    broken = [report for report in reports if not report["valid"]]
    if as_json:
        summary: _Report = {"checked": len(reports), "broken": len(broken), "issues": broken}
        json_result(summary)
    else:
        for report in broken:
            print(  # noqa: T201 - the shell prints
                f"#{report['external_id']}: "
                + "; ".join(fault["words"] for fault in _fault_list(report["faults"]))
            )
    return 0 if not broken else 1


def _check_one(repo: str, number: str, *, as_json: bool) -> int:
    """One issue's grammar faults, with the loop's own board-context words."""
    try:
        issue = _read_one_issue(repo, number)
    except DeliveryError as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step=f"dev-org issue-check {number}",
        ) from error
    if issue is None:
        report: _Report = {"valid": False, "missing": ["no such issue"]}
        if as_json:
            json_result(report)
        else:
            print(f"dev-org issue-check: #{number} does not exist")  # noqa: T201 - the shell prints
        return 1
    peer_view = _read_peers(repo, number)
    report = _one_report(peer_view, issue, title=str(issue.title or number))
    report["source"] = f"#{issue.external_id}"
    if as_json:
        json_result(report)
    else:
        _print_one(report)
    return 0 if report["valid"] else 1


def _open_numbers(gh: str, repo: str) -> list[dict[str, object]]:
    """Every open issue number on the board (for dependency resolution)."""
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "issue", "list", "-R", repo, "--state", "open", "--limit", "500", "--json", "number"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return []
    parsed = json.loads(probe.stdout)
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _read_one_issue(repo: str, number: str) -> BoardIssue | None:
    """One issue as the selector sees it (open or not), or None when unknown.

    Reads a single issue's labels, body, and state and resolves its declared
    ``## Depends on`` against the board, so ``issue-check`` and the loop judge
    the grammar by exactly the same facts. None when the issue does not exist,
    so the caller can report that plainly.
    """
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "issue", "view", number, "-R", repo, "--json", "number,title,labels,body,state"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return None
    raw = json.loads(probe.stdout)
    open_numbers = frozenset(str(item["number"]) for item in _open_numbers(gh, repo))
    labels = frozenset(str(label["name"]) for label in (raw.get("labels") or []))
    body = str(raw.get("body") or "")
    return BoardIssue(
        external_id=str(raw.get("number") or number),
        title=str(raw.get("title") or number),
        labels=labels,
        has_open_pr=False,
        body=body,
        blocked_by=parse_blocked_by(body) & open_numbers,
        dependencies=dependency_states(
            body,
            open_numbers=open_numbers,
            closed=_closed_issue_states(gh, repo, body, open_numbers=open_numbers),
        ),
    )


def _closed_issue_states(
    gh: str,
    repo: str,
    body: str,
    *,
    open_numbers: frozenset[str],
) -> dict[str, str]:
    """The closed state of a body's ``## Depends on`` numbers, or ``completed``.

    Matches the loop's one read: a declared dependency that is not on the
    open board has already closed, so its state is ``completed`` unless it
    was closed as ``not_planned``. A number the closed read cannot show is
    left out and the parser reports it as no issue here — never guessed.
    """
    depends_on = frozenset(str(number) for number in parse_issue(body).depends_on)
    needed = depends_on - open_numbers
    if not needed:
        return {}
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "closed",
            "--limit",
            "500",
            "--json",
            "number,stateReason",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return {}
    states: dict[str, str] = {}
    for item in json.loads(probe.stdout):
        number = str(item.get("number"))
        if number in needed:
            reason = str(item.get("stateReason") or "").upper()
            states[number] = "not_planned" if reason == "NOT_PLANNED" else "completed"
    return states


def _read_peers(repo: str, number: str) -> list[BoardIssue]:
    """Every other open issue as the selector sees it, for the grammar checks.

    The loop's slice grammar judges ``bad_epic``, ``bad_depends`` and
    ``circle`` from the board facts the open issues carry (which issue
    numbers exist, which are epics, and each issue's own dependencies), so
    issue-check needs the same board view the loop reads. The target issue
    itself is excluded. A peer that cannot be read is skipped, never guessed.
    """
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            "500",
            "--json",
            "number,title,labels,body",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return []
    open_numbers = frozenset(str(item["number"]) for item in _open_numbers(gh, repo))
    try:
        raw_issues = json.loads(probe.stdout)
    except ValueError:
        return []
    peers: list[BoardIssue] = []
    for raw in raw_issues:
        if str(raw.get("number")) == number:
            continue
        labels = frozenset(str(label["name"]) for label in (raw.get("labels") or []))
        body = str(raw.get("body") or "")
        peers.append(
            BoardIssue(
                external_id=str(raw.get("number")),
                title=str(raw.get("title") or ""),
                labels=labels,
                body=body,
                blocked_by=parse_blocked_by(body) & open_numbers,
            )
        )
    return peers


def _read_open_issues(repo: str) -> list[BoardIssue]:
    """Every open issue on the board, for the ``--all`` sweep."""
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            "500",
            "--json",
            "number,title,labels,body",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        raise DeliveryError("the board cannot be read")
    open_numbers = frozenset(str(item["number"]) for item in _open_numbers(gh, repo))
    try:
        raw_issues = json.loads(probe.stdout)
    except ValueError:
        raise DeliveryError("the board cannot be read") from None
    issues: list[BoardIssue] = []
    for raw in raw_issues:
        labels = frozenset(str(label["name"]) for label in (raw.get("labels") or []))
        body = str(raw.get("body") or "")
        issues.append(
            BoardIssue(
                external_id=str(raw.get("number")),
                title=str(raw.get("title") or ""),
                labels=labels,
                body=body,
                blocked_by=parse_blocked_by(body) & open_numbers,
            )
        )
    return issues
