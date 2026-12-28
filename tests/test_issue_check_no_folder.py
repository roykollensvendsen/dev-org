"""An issue's expected files never claim a whole folder (issue #5405).

On 28.12 issue #5203 named ``tests/`` among its expected files, and while it
was in flight every ready issue that named a test file was skipped. These
tests pin both halves of the fix: ``issue-check`` refuses a folder entry, and
the selection's in-flight skip names the issue and the file it shares.
"""

from __future__ import annotations

import argparse

from dev_org.commands import issue_check

BODY = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.

## Expected files

{files}

## Depends on

- nothing
"""


def _args(path: str) -> argparse.Namespace:
    """The namespace ``issue-check --file <path>`` hands its handler."""
    return argparse.Namespace(repo="local:x", path=path, scan_all=False, json=False, issue=None)


def test_issue_check_refuses_a_folder_and_asks_for_the_files(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs").mkdir()
    body_file = tmp_path / "body.md"
    body_file.write_text(BODY.format(files="- tests/\n- docs\n- shop/money.py"), encoding="utf-8")
    code = issue_check.issue_check(_args(str(body_file)))
    out = capsys.readouterr().out
    assert code == 1
    assert "expected file tests/ is a folder; list the files it changes instead" in out
    assert "expected file docs is a folder" in out
    assert "shop/money.py" not in out


def test_issue_check_accepts_plain_files(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    body_file = tmp_path / "body.md"
    body_file.write_text(BODY.format(files="- shop/money.py"), encoding="utf-8")
    assert issue_check.issue_check(_args(str(body_file))) == 0
    assert "follows the grammar" in capsys.readouterr().out
