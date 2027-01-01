"""The ``issue-check`` command: validate one issue body against the slice grammar (GH-566).

The loop's selection refuses a body that breaks the slice grammar, but until
now nothing validated a body when it was created or edited, so a malformed
body entered the board silently and waited forever (2026-12-09: 86 of 102
open issues failed the grammar, and a six-issue chain sat unpickable because
the bodies missed the grammar's sections). ``issue-check`` is that write-path
gate: it reads one body and reports every grammar fault with the same words
the loop's selection uses, and stops at a non-zero exit when the body is not
grammar-valid, so a scheduler or a person can act before the body reaches the
board.

``dev-org issue-check <n>`` checks one open issue on the board; ``--file
<path>`` checks a body kept in a file (so a new issue can be proven valid
before it is created); ``--all`` scans every open issue and lists the
grammar-broken ones machine-readably, so the watch and the organisation's audit can
sweep the historical tail. Reading is read-only: nothing here writes to the
board.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.plan.slices.slice_check_door import DeliveryError, parse_body, read_slice, size_advice
from dev_org.entries.cli import cli_shell
from dev_org.entries.cli import issue_size as issue_size_lines
from dev_org.entries.cli.cli_shell import issue_arg, no_such_issue, unreachable, usage
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable

    from dev_org.core.plan.slices.slice_check_door import BoardIssue, ParsedSlice

#: The GitHub repository the board commands read, the same default deliveries use.
_REPO_DEFAULT = "roykollensvendsen/dev-org"


def issue_check(args: argparse.Namespace) -> int:
    """Report the grammar faults of one body, or sweep every open issue (GH-566).

    Exactly one of ``<issue>``, ``--file <path>`` and ``--all`` selects the
    body(ies) to judge. The faults are the grammar's own words, the same
    ``slice_reasons`` feeds the loop's pick, so a fresh check and the loop
    agree on what is grammar-valid. It exits non-zero when a checked body is
    not grammar-valid, and never writes to the board.
    """
    repo = str(getattr(args, "repo", _REPO_DEFAULT))
    path = str(getattr(args, "path", "") or "")
    scan_all = bool(getattr(args, "scan_all", False))
    as_json = bool(getattr(args, "json", False))
    typed_issue = getattr(args, "issue", "") or ""
    modes = int(bool(typed_issue)) + int(bool(path)) + int(scan_all)
    if modes != 1:
        _require_one_mode()
    if typed_issue:
        number = str(issue_arg(typed_issue or None, command="issue-check"))
        return _check_issue(number, repo, as_json=as_json)
    if path:
        return _check_file(path, as_json=as_json)
    return _check_all(repo, as_json=as_json)


def _require_one_mode() -> None:
    """Refuse an empty or an ambiguous selection (exit 2)."""
    raise usage(
        "issue-check needs exactly one of: an issue, --file <path>, or --all",
        why="the body to check is not clear",
        next_step="dev-org issue-check --help",
    )


def _check_issue(number: str, repo: str, *, as_json: bool) -> int:
    """Report one issue on the board, or name it when it does not exist."""
    try:
        issues = board_wiring.fetch_open_issues(repo)
    except DeliveryError as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step="install gh and authenticate, or read the board with --repo local:<dir>",
        ) from error
    target = next((issue for issue in issues if issue.external_id == number), None)
    if target is None:
        report = {"external_id": number, "valid": False, "faults": ["no such issue"]}
        if as_json:
            cli_shell.json_result(report)
            return 1
        raise no_such_issue(
            f"#{number} does not exist",
            why="the board knows no open issue with that number",
            next_step="dev-org status",
        )
    code = _report_one(read_slice(target, issues), f"#{number}", {"external_id": number}, as_json=as_json)
    if not as_json:
        _report_size(target.body, repo)
    return code


def _report_size(body: str, repo: str) -> None:
    """Print the issue's estimated minutes and size warnings; they never refuse it (issue #4441)."""
    history = issue_size_lines.load_history(repo, _trace_path())
    reach = issue_size_lines.module_reach(Path.cwd())
    for line in size_advice(body, history, reach):
        cli_shell.result(line)


def _trace_path() -> Path:
    """Where the trace of past deliveries is kept."""
    return settings.CONFIG_DIR / "follow.jsonl"


def issue_size(args: argparse.Namespace) -> int:
    """The ``issue-size`` command: print which issue traits ended deliveries unfinished (issue #4441)."""
    for line in issue_size_lines.measure_lines(args, _trace_path()):
        cli_shell.result(line)
    return 0


def _grammar_of_issue(issue: BoardIssue, peers: list[BoardIssue]) -> list[str]:
    """The issue's grammar faults in the loop's words, with the board facts.

    ``read_slice`` assembles the same board facts the loop's ``slice_reasons``
    reads, so an issue's type/priority, epic reference, dependency resolution
    and circles are judged from what is known, never guessed.
    """
    return _concerns(read_slice(issue, peers))


def _concerns(parsed: ParsedSlice) -> list[str]:
    """What refuses a read body: its grammar faults, then the whole folders it names."""
    return [fault.words for fault in parsed.faults] + folder_faults(parsed.expected_files)


def folder_faults(entries: Iterable[str]) -> list[str]:
    """One fault for each expected-files entry that names a whole folder (issue #5405).

    A folder claims every file under it, so one broad issue holds back every
    other issue that names a file inside it while it is in flight. An entry is
    a folder when it ends in ``/`` or names a directory in this checkout.
    """
    return [
        f"expected file {entry} is a folder; list the files it changes instead"
        for entry in entries
        if entry.endswith("/") or Path(entry).is_dir()
    ]


def _check_file(path: str, *, as_json: bool) -> int:
    """Report one body kept on disk, judged by its section grammar alone."""
    label = Path(path).name
    return _report_one(parse_body(_read_body_file(path)), label, {"file": label}, as_json=as_json)


def _read_body_file(path: str) -> str:
    """The body text one file holds, or an error naming the fault (exit 1)."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise cli_shell.failed(
            f"the body file cannot be read: {path}",
            why=str(error),
            next_step="point --file at a readable markdown or text file",
        ) from error


def _check_all(repo: str, *, as_json: bool) -> int:
    """Sweep every open issue and list the grammar-broken ones machine-readably."""
    try:
        issues = board_wiring.fetch_open_issues(repo)
    except DeliveryError as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step="install gh and authenticate, or read the board with --repo local:<dir>",
        ) from error
    broken = _broken_issues(issues)
    if as_json:
        _print_sweep_as_json(len(issues), broken)
    else:
        _print_sweep_as_text(len(issues), broken)
    return 0 if not broken else 1


def _broken_issues(issues: list[BoardIssue]) -> list[tuple[BoardIssue, list[str]]]:
    """The issues that break the grammar, each with its faults, in board order."""
    judged = [(issue, _grammar_of_issue(issue, issues)) for issue in issues]
    return [(issue, concerns) for issue, concerns in judged if concerns]


def _print_sweep_as_json(scanned: int, broken: list[tuple[BoardIssue, list[str]]]) -> None:
    """Print the sweep as one JSON object: how many were read, and the broken ones."""
    listed = [{"external_id": issue.external_id, "faults": concerns} for issue, concerns in broken]
    cli_shell.json_result({"scanned": scanned, "broken": listed})


def _print_sweep_as_text(scanned: int, broken: list[tuple[BoardIssue, list[str]]]) -> None:
    """Print one line for each broken issue, then one line that sums up the sweep."""
    for issue, concerns in broken:
        cli_shell.result(f"#{issue.external_id}\t{'; '.join(concerns)}")
    if broken:
        cli_shell.result(f"dev-org issue-check: {len(broken)} of {scanned} open issues break the grammar")
        return
    noun = "issue" if scanned == 1 else "issues"
    cli_shell.result(f"dev-org issue-check: all {scanned} open {noun} follow the grammar")


def _report_one(parsed: ParsedSlice, label: str, named: dict[str, str], *, as_json: bool) -> int:
    """Print one body's verdict and its notes, as text or JSON, and give the exit code.

    Only a fault refuses the body. A note is shown to the writer, marked as
    one, and never changes the exit code (BOARD-R6, BOARD-R45).
    """
    concerns = _concerns(parsed)
    notes = [note.words for note in parsed.notes]
    code = 1 if concerns else 0
    if as_json:
        cli_shell.json_result({**named, "valid": not concerns, "faults": concerns, "notes": notes})
        return code
    verdict = "breaks the grammar:" if concerns else "follows the grammar"
    cli_shell.result(f"dev-org issue-check: {label} {verdict}")
    for line in [*concerns, *(f"note: {words}" for words in notes)]:
        cli_shell.result(f"  {line}")
    return code


__all__ = ["issue_check", "issue_size"]
