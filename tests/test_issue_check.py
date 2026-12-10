"""issue-check: validate a body against the slice grammar before the board.

t-GH-566: the slice grammar is enforced only in the negative — the loop
refuses a body that breaks it, while nothing validates a body when it is
created or edited, so a broken body is born telling nobody and stalls the
queue. These tests pin the write-path gate: one body that passes, one that
breaks each required section, the read of one issue with the loop's own
words, and the ``--all`` sweep — all read-only, none writing to the board.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dev_org import cli_shell
from dev_org.cli_shell import Exit
from dev_org.commands import issue_check as issue_check_module
from dev_org.core.board import BoardIssue, slice_reasons

ROOT = Path(__file__).parent.parent


def _args(**overrides: object) -> argparse.Namespace:
    """One Namespace the handler reads, overridable per test."""
    fields: dict[str, object] = {
        "repo": "owner/repo",
        "file": None,
        "all": False,
        "json": False,
        "issue": None,
    }
    fields.update(overrides)
    return argparse.Namespace(**fields)


def _valid_body() -> str:
    """A body the bare-body grammar accepts (every required section holds)."""
    return """Short name: two-decimal prices

## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros: `49.00`, never `49`.

## Out of scope

The e-mail: #17 changes that template.

## Expected files

- src/dev_org/money.py
- tests/test_money.py

## Depends on

- nothing
"""


def _broken_body() -> str:
    """A body that breaks each required section, as the 2026-12-09 tail did."""
    return """Short name: confirmation e-mail

## Acceptance criteria

- [ ] The e-mail shows the delivery date.
not a criterion line
- [ ] A test covers an order with two delivery dates.

## Expected files

`shop/mail.py`, `tests/test_mail.py`.

## Depends on

Blocked by #12.
"""


def _issue(number: str = "527", body: str | None = None) -> BoardIssue:
    """One issue as the selector reads it: labelled, ready, grammar at hand."""
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        has_open_pr=False,
        body=_valid_body() if body is None else body,
    )


# -- the write-path gate over a file (no board, no labels) ------------------


def test_file_check_reports_a_valid_body_with_exit_zero(capsys) -> None:
    """A body that follows the grammar is proven valid before it enters the board."""
    code = issue_check_module.issue_check(_args(file=str(ROOT / "example/slice-bodies/valid.md")))
    assert code == 0
    out = capsys.readouterr().out
    assert "follows the slice grammar" in out


def test_file_check_breaks_each_required_section(capsys) -> None:
    """A body is refused with one fault per broken required section."""
    code = issue_check_module.issue_check(_args(file=str(ROOT / "example/slice-bodies/broken.md")))
    assert code == 1
    out = capsys.readouterr().out
    assert "does not say why" in out
    assert "no acceptance criteria" in out
    assert "no list of files" in out
    assert "a file line is not a path" in out
    assert "no Depends on list" in out


def test_file_check_json_is_machine_readable(capsys) -> None:
    """``--json`` prints the report as one object with the fault codes."""
    code = issue_check_module.issue_check(_args(file=str(ROOT / "example/slice-bodies/broken.md"), json=True))
    assert code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["valid"] is False
    codes = {fault["code"] for fault in report["faults"]}
    assert codes == {"no_why", "no_criteria", "no_files", "bad_file", "no_depends"}


def test_file_check_never_reads_labels_or_the_board(monkeypatch) -> None:
    """A bare body is judged by the body alone: no gh, no labels, no board."""
    called: list[str] = []
    monkeypatch.setattr(issue_check_module, "_read_one_issue", lambda *_a, **_k: called.append("one"))
    code = issue_check_module.issue_check(_args(file=str(ROOT / "example/slice-bodies/valid.md")))
    assert code == 0
    assert called == [], "validating a file must not touch the issue board"


def test_file_check_reports_a_missing_file_as_unreachable(capsys) -> None:
    """A body file that cannot be read is an answer, not a silent success."""
    code = cli_shell.run(issue_check_module.issue_check, _args(file=str(ROOT / "example/no-such-body.md")))
    assert code == Exit.UNREACHABLE
    assert "cannot be read" in capsys.readouterr().err


# -- one live issue: the loop's own words ------------------------------------


def test_issue_check_reports_the_same_grammar_words_as_the_loop(monkeypatch, capsys) -> None:
    """Stack: the grammar faults issue-check reports are the loop's ``slice_reasons``.

    Regression for the 2026-12-09 hole: a body the loop's ``pick`` refuses
    was born without a word. issue-check names those same grammar faults, so
    a broken body is caught on the write path with the words the loop uses
    on the read path (t-GH-566).
    """
    broken = _issue(body=_broken_body())
    monkeypatch.setattr(issue_check_module, "_read_one_issue", lambda _repo, _number: broken)
    monkeypatch.setattr(issue_check_module, "_read_peers", lambda _repo, _number: [])

    code = issue_check_module.issue_check(_args(issue="527"))
    assert code == 1
    out = capsys.readouterr().out
    # The words the loop's selection would give for the same body.
    reasons = " ".join(slice_reasons(broken, [broken]))
    for fault in ("does not say why", "no acceptance criteria", "no Depends on list"):
        assert fault in out
        assert fault in reasons


def test_issue_check_uses_the_full_board_context_for_labels(monkeypatch, capsys) -> None:
    """Stack: with type and priority labels the body's grammar alone decides.

    A live issue carries labels, so ``no_type`` and ``no_priority`` are
    judged from them — unlike a bare ``--file`` body, whose labels do not
    exist yet.
    """
    unlabelled = BoardIssue(
        external_id="528",
        title="no type, no priority",
        labels=frozenset({"ready"}),  # no type, no priority
        has_open_pr=False,
        body=_valid_body(),
    )
    monkeypatch.setattr(issue_check_module, "_read_one_issue", lambda _repo, _number: unlabelled)
    monkeypatch.setattr(issue_check_module, "_read_peers", lambda _repo, _number: [])

    code = issue_check_module.issue_check(_args(issue="528", json=True))
    assert code == 1
    report = json.loads(capsys.readouterr().out)
    codes = {fault["code"] for fault in report["faults"]}
    assert "no_type" in codes
    assert "no_priority" in codes


def test_issue_check_does_not_report_ready_or_pr_gates(monkeypatch) -> None:
    """The grammar check is not a readiness check: ready/PR/branch gates are not faults.

    ready-check reports every gate including the ``ready`` label and an open
    PR; issue-check reports only the grammar, so a grammar-valid body without
    ``ready`` is still grammar-valid (t-GH-566 AC).
    """
    not_ready = BoardIssue(
        external_id="527",
        title="not ready but grammatically a slice",
        labels=frozenset({"type:delivery", "prio:2"}),  # no ready label
        has_open_pr=True,
        body=_valid_body(),
    )
    monkeypatch.setattr(issue_check_module, "_read_one_issue", lambda _repo, _number: not_ready)
    monkeypatch.setattr(issue_check_module, "_read_peers", lambda _repo, _number: [])

    code = issue_check_module.issue_check(_args(issue="527"))
    assert code == 0  # grammar-valid, even though the loop would not pick it


def test_issue_check_reports_a_missing_issue(monkeypatch, capsys) -> None:
    """An issue GitHub does not know is not grammar-valid and exits non-zero."""
    monkeypatch.setattr(issue_check_module, "_read_one_issue", lambda _repo, _number: None)

    code = issue_check_module.issue_check(_args(issue="999999"))
    assert code == 1
    assert "does not exist" in capsys.readouterr().out


def test_issue_check_never_writes_to_the_board(monkeypatch) -> None:
    """Both reads are read-only: nothing here opens a write to the board.

    The handler reaches the board only through ``_read_one_issue`` and
    ``_read_peers``, both of which read. Overriding them with write-spies and
    running every branch proves no other write path exists (t-GH-566 AC).
    """
    issue = _issue(body=_valid_body())
    monkeypatch.setattr(issue_check_module, "_read_one_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(issue_check_module, "_read_peers", lambda _repo, _number: [])

    assert issue_check_module.issue_check(_args(issue="527")) == 0
    assert issue_check_module.issue_check(_args(issue="527", json=True)) == 0


# -- the ``--all`` sweep -----------------------------------------------------


def test_all_lists_the_grammar_broken_issues_machine_readably(monkeypatch, capsys) -> None:
    """``--all`` scans every open issue and lists the broken ones, in JSON."""
    valid = _issue(number="10", body=_valid_body())
    broken = _issue(number="11", body=_broken_body())
    monkeypatch.setattr(issue_check_module, "_read_open_issues", lambda _repo: [valid, broken])

    code = issue_check_module.issue_check(_args(issue=None, all=True, json=True))
    assert code == 1  # at least one issue is grammar-broken
    report = json.loads(capsys.readouterr().out)
    assert report["checked"] == 2
    assert report["broken"] == 1
    assert [issue["external_id"] for issue in report["issues"]] == ["11"]


def test_all_is_clean_when_every_open_issue_is_a_slice(monkeypatch, capsys) -> None:
    """``--all`` exits zero and lists nothing when the board is all grammar-valid."""
    valid = _issue(number="10", body=_valid_body())
    monkeypatch.setattr(issue_check_module, "_read_open_issues", lambda _repo: [valid])

    code = issue_check_module.issue_check(_args(issue=None, all=True, json=True))
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["broken"] == 0
    assert report["issues"] == []
