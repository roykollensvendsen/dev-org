"""Another issue's open pull request holds the top ready issue (BOARD-R46, issue #6656).

One look of ``dev-org start --once`` runs on the seams of GEN-R44: a board
folder, a folder of pull requests and a scripted engine, all in the test's own
temporary folders. The ``seam`` fixture fails any look that reaches GitHub.
"""

from __future__ import annotations

import functools
import json
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.tests.test_seams import cet, look, seam
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.service.board import look_wiring

if TYPE_CHECKING:
    import types

    import pytest

__all__ = ["seam"]

#: The fixture's top ready issue, of priority 1; it expects to change ``shop/cart.py``.
TOP = 11
#: The issue that the fixture's open draft, on branch ``devorg/16-orders-export``, belongs to.
HOLDER = 16
#: A ready issue that shares no file, and stands above the holder in the order.
FREE = 17


def add_issue(seam: types.SimpleNamespace, number: int, short_name: str, file: str, priority: str) -> None:
    """Write one more ready issue to the board folder."""
    body = (
        f"Short name: {short_name}\n\n## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Depends on\n\n- nothing\n\n## Expected files\n\n- {file}\n"
    )
    record = {
        "number": number,
        "title": short_name.capitalize(),
        "body": body,
        "labels": [{"name": name} for name in ("ready", "type:delivery", priority)],
        "milestone": None,
        "state": "OPEN",
        "comments": [],
    }
    (seam.board_dir / "issues" / f"{number}.json").write_text(json.dumps(record), encoding="utf-8")


def one_look(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[int], dict[str, str]]:
    """Run one look; return the issues whose attempt it started, and why each skipped issue waits."""
    skipped: dict[str, str] = {}

    def on_event(kind: str, payload: dict[str, object]) -> None:
        if kind == "loop.skipped":
            # The first reason is the pick's own; a later one only repeats that the issue waits.
            skipped.setdefault(str(payload["external_id"]), str(payload["reason"]))

    monkeypatch.setattr(look_wiring, "BoardLoop", functools.partial(BoardLoop, on_event=on_event))
    assert look(seam, cet(9, 0, 5)) == 0
    started = [r.issue for r in seam.log.read_all() if r.event_type == "delivery.started"]
    return started, skipped


def test_another_issues_open_pull_request_holds_the_top_ready_issue(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: the top issue waits, its reason names the pull request, and the holder's issue starts."""
    add_issue(seam, HOLDER, "orders export", "shop/cart.py", "prio:3")
    add_issue(seam, FREE, "about page", "shop/about.py", "prio:2")

    started, skipped = one_look(seam, monkeypatch)

    assert started == [HOLDER]
    assert f"held by #{HOLDER}'s open PR" in skipped[str(TOP)]


def test_the_top_ready_issue_starts_when_the_open_pull_request_shares_no_file(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shared file is what holds: the same pull request on another file holds nothing."""
    add_issue(seam, HOLDER, "orders export", "shop/export.py", "prio:3")

    started, skipped = one_look(seam, monkeypatch)

    assert started == [TOP]
    assert str(TOP) not in skipped
