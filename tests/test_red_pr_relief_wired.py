"""The loop's own red-PR sweep closes PR #3390 two hours after its hand-back (issue #3625).

``test_red_pr_relief`` builds its own sweep. This one takes the sweep the
merge step really builds, with its GitHub closer and its register in the
state folder, so the close is proven in the running loop's wiring.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.core.merge.ci.red_pr_sweep import HANDED_BACK, RELIEVED_EVENT
from dev_org.service.loop.loop_wiring import merge_step

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from dev_org.adapters.gateway.github import GitHubAdapter

_HANDED_BACK_AT = datetime.fromisoformat("2026-12-23T17:40:00+00:00")
_HEAD = "3390abc0ffee1234"
_LOG = "FAILED tests/test_rows.py::test_every_row_sits_where_its_rule_puts_it - AssertionError: row 4"


@dataclass
class _Github3390:
    """PR #3390 for issue #3307, red on the head it went back on."""

    open: bool = True
    comments: list[tuple[str, str]] = field(default_factory=list)

    def list_open_prs(self) -> list[dict[str, object]]:
        pr: dict[str, object] = {"number": "3390", "head_sha": _HEAD, "branch": "devorg/3307-rows"}
        return [pr] if self.open else []

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "run_id": "9", "head_sha": _HEAD, "log": _LOG}]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id
        self.open = fields.get("state") != "closed"


def test_the_loops_own_sweep_closes_pr_3390_after_2_hours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1/AC2: the merge step's sweep closes the handed-back PR and records the relief."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    github = _Github3390()
    events: list[tuple[str, dict[str, object]]] = []
    now = {"at": _HANDED_BACK_AT}

    def clock() -> float:
        return now["at"].timestamp()

    def emit(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    built = merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), emit)
    # The red source, the closer and the register stay as the loop wires them;
    # the other GitHub calls are left out.
    sweep = replace(
        built,
        clock=clock,
        release=None,
        from_main=None,
        update=None,
        rerun=None,
        stalls=None,
        draft=None,
    )
    sweep.register.hold_for_handback("3307", "3390")
    sweep.register.note_red("3390", HANDED_BACK)
    sweep.register.note_red("3390@head", _HEAD)
    sweep()
    now["at"] += timedelta(hours=1, minutes=59)
    sweep()
    assert github.open
    now["at"] = _HANDED_BACK_AT + timedelta(hours=2)
    sweep()
    assert not github.open
    assert "test_every_row_sits_where_its_rule_puts_it" in dict(github.comments)["3307"]
    assert [p["pr"] for kind, p in events if kind == RELIEVED_EVENT] == ["3390"]
