"""Actual files on an issue: what a delivered branch changed, recorded.

The overlap check between two lanes reads the files a delivery actually
changed once its pull request is open (t-GH-544), not the ``## Expected
files`` guess written before the work. These tests pin the gateway surface
that writes the ``## Actual files`` section into the issue and the pure
writer behind it, plus the runner's best-effort call that feeds it.
"""

from __future__ import annotations

from dev_org.core.board import actual_files, expected_files, set_actual_files
from dev_org.gateway.service import GatewayService


class _FakeBoard:
    """A board double that keeps one issue's body."""

    def __init__(self, body: str) -> None:
        """Start with one issue body."""
        self.body = body
        self.updates: list[dict[str, object]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue's fields as the gateway reads them."""
        del external_id
        return {"external_id": "77", "body": self.body}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record an issue update."""
        del external_id
        self.updates.append(fields)
        if "body" in fields:
            self.body = str(fields["body"])


def test_record_actual_files_writes_the_section_through_the_board() -> None:
    """The gateway recomposes the issue body and updates the board.

    ``record_actual_files`` reads the issue, replaces or inserts the
    ``## Actual files`` section, leaves ``## Expected files`` alone, and
    writes the new body back through the board adapter.
    """
    board = _FakeBoard("## Expected files\n- src/expected.py\n")
    gateway = GatewayService(board=board, git=None, policy=None)  # type: ignore[arg-type]

    gateway.record_actual_files("77", ["src/actual.py", "tests/test_actual.py"])

    assert board.body != "## Expected files\n- src/expected.py\n"
    assert expected_files(board.body) == frozenset({"src/expected.py"})
    assert actual_files(board.body) == frozenset({"src/actual.py", "tests/test_actual.py"})
    assert board.updates
    assert "body" in board.updates[-1]


def test_record_actual_files_skips_the_write_when_the_body_is_unchanged() -> None:
    """A body that already lists the files writes nothing (idempotent)."""
    body = set_actual_files("## Expected files\n- src/expected.py\n", ["src/actual.py"])
    board = _FakeBoard(body)
    gateway = GatewayService(board=board, git=None, policy=None)  # type: ignore[arg-type]

    gateway.record_actual_files("77", ["src/actual.py"])

    assert board.updates == []  # nothing changed, nothing written
