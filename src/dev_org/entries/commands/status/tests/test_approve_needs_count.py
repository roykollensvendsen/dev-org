"""``dev-org approve`` ends with the count of what still needs the operator (CLI-R25, BOX-R6).

The approve command runs against a held split board; the overview it reads
afterwards is a stand-in, so each test chooses how many items wait on the
operator and which source could be read.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dev_org import cli
from dev_org.core.plan.slices.split.tests.split_board import timeout_board
from dev_org.entries.commands import approve as approve_command
from dev_org.entries.commands import status as status_module


def _overview(waiting: int, *, board_ok: bool = True, log_ok: bool = True) -> SimpleNamespace:
    """An overview with ``waiting`` other issues in NEEDS YOU."""
    entries = [(SimpleNamespace(external_id=str(100 + n)),) for n in range(waiting)]
    return SimpleNamespace(blocks={"needs_you": entries}, board_ok=board_ok, log_ok=log_ok, view=None)


def _approve(monkeypatch: pytest.MonkeyPatch, seen: SimpleNamespace, *, dry_run: bool = False) -> int:
    """Run ``dev-org approve 16`` against a held split board and the given overview."""
    board = timeout_board()
    monkeypatch.setattr(approve_command, "_board_for", lambda _repo: board)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: False)
    monkeypatch.setattr(status_module, "read_overview", lambda _records: seen)
    monkeypatch.setattr("dev_org.foundation.support.hub_repo.hub_repository", lambda: "owner/repo")
    return cli.main(["approve", "16", *(["--dry-run"] if dry_run else [])])


@pytest.mark.parametrize(("waiting", "ending"), [(1, "1 needs you now"), (3, "3 need you now")])
def test_approve_ends_with_the_needs_you_count(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, waiting: int, ending: str
) -> None:
    """AC1: the last line gives the NEEDS YOU count, in the words answer uses."""
    assert _approve(monkeypatch, _overview(waiting)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("dev-org approve: split #16 into")
    assert lines[-1] == ending


def test_approve_with_nothing_waiting_says_so_and_exits_0(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: a true nothing is said in words, and the exit code stays 0."""
    assert _approve(monkeypatch, _overview(0)) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "0 need you now"


@pytest.mark.parametrize(
    ("seen", "ending"),
    [
        (_overview(0, board_ok=False), "unknown how many need you now: the board cannot be read"),
        (_overview(2, log_ok=False), "at least 2 need you now: the log cannot be read"),
        (_overview(0, log_ok=False), "unknown how many need you now: the log cannot be read"),
    ],
)
def test_approve_never_shows_a_count_it_could_not_read_as_0(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, seen: SimpleNamespace, ending: str
) -> None:
    """AC3: an unread board reads ``unknown``, an unread log ``at least``, never 0."""
    assert _approve(monkeypatch, seen) == 0
    assert capsys.readouterr().out.splitlines()[-1] == ending


def test_a_dry_run_approve_adds_no_count(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dry run writes nothing, so it ends on its own line rather than a count."""
    assert _approve(monkeypatch, _overview(1), dry_run=True) == 0
    assert capsys.readouterr().out.splitlines() == [
        "dev-org approve: would carry out the split of #16 (part 2); dry run, nothing written."
    ]
