"""The loop's merge step is built in one place, its parts in a fixed order (issue #2798)."""

from __future__ import annotations

import argparse
import ast
import pathlib
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.github_sent_back import ConflictReturnMixin
from dev_org.core.board.issues import waiting_conflicts
from dev_org.core.merge.drafts import ready_on_ci_round, stranded_drafts
from dev_org.core.merge.drafts.ready_on_ci import WaitingDraft
from dev_org.core.merge.gate import merge_pass_clock
from dev_org.core.merge.gate.merge_timer import MergeTimer
from dev_org.core.observe.quality.quality import measure
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.cli import file_slots, quality_refresh
from dev_org.entries.commands.merge import merge_step_wiring
from dev_org.entries.commands.work import workspace_round
from dev_org.model.board.board import BoardIssue
from dev_org.model.machines import hub_checks
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.loop_wiring import merge_step as loop_merge_step

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter

_IN_ORDER = [
    "sweep failed pull requests",
    "adopt stray drafts",
    "look at drafts waiting on CI",
    "merge pass",
    "clean up worktrees",
    "refresh quality",
]


def _noting(ran: list[str], name: str, result: object = None) -> Callable[..., object]:
    """A stand-in that takes anything and notes that it ran."""

    def part(*_args: object, **_kwargs: object) -> object:
        ran.append(name)
        return result

    return part


class _Refresher:
    def __init__(self, ran: list[str]) -> None:
        self.maybe_start = _noting(ran, "refresh quality")


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The parts that ran, each one a stand-in; the code that orders them is the real one."""
    names: list[str] = []
    sweep, adopt, look, merge, clean, _ = _IN_ORDER
    monkeypatch.setattr(loop_merge_step, "loop_red_sweep", lambda _board, _emit: _noting(names, sweep))
    monkeypatch.setattr(stranded_drafts, "adopt_orphans", _noting(names, adopt))
    monkeypatch.setattr(ready_on_ci_round.WAITING, "all", lambda: ["a waiting draft"])
    monkeypatch.setattr(ready_on_ci_round, "look_round", _noting(names, look))
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda *_a, **_k: _noting(names, merge, "merged #1"))
    monkeypatch.setattr(workspace_round, "WorkspaceRound", lambda *_a: _noting(names, clean))
    monkeypatch.setattr(quality_refresh, "loop_refresher", lambda _workspace, _history: _Refresher(names))
    return names


def _board(_repo: str) -> GitHubAdapter:
    return cast("GitHubAdapter", object())


def _without_slots(events: list[tuple[str, dict[str, object]]]) -> list[tuple[str, dict[str, object]]]:
    """The records left once each round's reading of /tmp's file slots (issue #4644) is set aside."""
    return [event for event in events if event[0] != file_slots.TMP_SLOTS_EVENT]


def _build(
    *, loop: bool, events: list[tuple[str, dict[str, object]]]
) -> tuple[Callable[[], object] | None, MergeTimer | None]:
    args = argparse.Namespace(repo="owner/repo", loop=loop)
    return merge_step_wiring.step_and_timer(
        args, lambda kind, payload: events.append((kind, payload)), _board, _board
    )


def test_the_parts_run_in_order_and_only_a_continuous_loop_gets_a_timer(ran: list[str]) -> None:
    """A single look gets the step itself; a continuous loop gets the same step on a timer."""
    events: list[tuple[str, dict[str, object]]] = []
    step, no_timer = _build(loop=False, events=events)
    assert no_timer is None
    assert step is not None
    assert ran == []  # building the step runs none of its parts
    assert step() == "merged #1"
    assert ran == _IN_ORDER

    ran.clear()
    no_step, timer = _build(loop=True, events=events)
    assert no_step is None
    assert isinstance(timer, MergeTimer)
    assert timer.run_if_due()
    assert ran == _IN_ORDER
    events = _without_slots(events)
    assert events[0] == ("loop.merge", {"pass": "merged #1"})
    kind, timed = events[1]
    assert kind == "merge.pass_timed"
    assert set(cast("dict[str, float]", timed["steps"])) == {"hand_back", "arm"}  # the wired kinds report


def test_the_wired_rerun_and_conflict_repair_report_their_own_kinds(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop's CI rerun and conflict repair count on the pass clock as their own kinds (issue #4404)."""
    monkeypatch.setattr(loop_merge_step, "first_rerun_on", lambda _board, _emit: lambda _issue: True)
    monkeypatch.setattr(
        loop_merge_step, "conflict_step_on", lambda _board, _emit: lambda pr: f"handed on {pr}"
    )
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda *_a, **_k: lambda: "merged #1")
    handed: list[Callable[[str], str]] = []
    real_handing_on = waiting_conflicts.handing_on

    def emit(_kind: str, _payload: dict[str, object]) -> None:
        return None

    def keeping(
        sweep: Callable[[], object],
        gateway: Callable[[], object],
        _emit: object,
        hand_on: Callable[[str], str],
    ) -> object:
        handed.append(hand_on)
        return real_handing_on(sweep, gateway, emit, hand_on)

    monkeypatch.setattr(waiting_conflicts, "handing_on", keeping)
    loop_merge_step.merge_step("owner/repo", emit, _board, _board, lambda step, _repo, _emit: step)
    sweep = loop_merge_step.loop_red_sweep(lambda: _board("owner/repo"), emit)
    assert sweep.rerun is not None
    pass_clock = merge_pass_clock.PassClock()
    token = merge_pass_clock.opened(pass_clock)
    try:
        sweep.rerun("4404")
        assert handed[0]("2905") == "handed on 2905"
    finally:
        merge_pass_clock.closed(token)
    assert set(pass_clock.seconds) == {"ci_rerun", "conflict_repair"}


class _ConflictingDraft(ConflictReturnMixin):
    """GitHub with one waiting draft in conflict, and the comments and labels put on it."""

    def __init__(self) -> None:
        self.written: list[tuple[str, str]] = []

    def pr_head(self, *, pr: str) -> dict[str, object]:
        return {"state": "open", "merged": False, "head": "abc", "body": pr, "conflicts": True}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "2905", "branch": "devorg/2897-x", "head_sha": "abc", "draft": True}]

    def conflict_hunks(self, *, pr: str) -> list[str]:
        return [f"src/a.py:{pr}"]

    def issue_comments(self, external_id: str) -> list[str]:
        return [body for number, body in self.written if number == external_id]

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.written.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.written.append((external_id, label))


def test_the_loops_step_hands_a_conflicting_draft_to_the_merge_pass_conflict_step(
    ran: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The real wiring sends the draft back to its engine and never looks at its CI (issue #2920)."""
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    register.add(WaitingDraft(pr="2905", head="abc", criteria={}, closing_line="Closes #2897"))
    monkeypatch.setattr(ready_on_ci_round, "WAITING", register)
    monkeypatch.setattr(ready_on_ci_round.with_ready_on_ci, "__defaults__", (register, None))
    github = _ConflictingDraft()
    events: list[tuple[str, dict[str, object]]] = []
    merge_step_wiring.merge_step(
        "owner/repo",
        lambda kind, payload: events.append((kind, payload)),
        lambda _repo: cast("GitHubAdapter", github),
        lambda _repo: github,
    )()
    assert "look at drafts waiting on CI" not in ran
    assert [number for number, _ in github.written] == ["2905", "GH-2897"]
    events = _without_slots(events)
    assert [kind for kind, _ in events] == ["merge.conflict_returned", waiting_conflicts.CONFLICT_EVENT]
    assert events[-1][1] == {"pr": "2905", "head": "abc", "step": "its engine"}


def _stop() -> None:
    """Take the loop to stopped the way ``dev-org stop`` does."""
    assert loop_control.stop_loop(argparse.Namespace()) == 0


def _start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the loop to running the way ``dev-org start`` does, on a hub that lacks nothing."""
    monkeypatch.setattr(hub_checks, "first_missing", lambda _facts: None)
    assert loop_control.start_loop(argparse.Namespace()) == 0


def test_a_stopped_loop_merges_nothing_and_says_so_once(ran: list[str]) -> None:
    """While the stored state says stopped, no merge pass runs and the hold is journaled once."""
    _stop()
    events: list[tuple[str, dict[str, object]]] = []
    _, timer = _build(loop=True, events=events)
    assert timer is not None
    assert timer.run_if_due()
    assert ran == []
    hold = loop_control.StoppedHold(lambda kind, payload: events.append((kind, payload)))
    step = hold.merging(lambda: ran.append("merge pass"))
    step()
    step()
    assert ran == []
    held = [kind for kind, _ in events if kind == "loop.held_stopped"]
    assert len(held) == 2  # one per hold, the timer's and this one, never one per pass


def test_a_mergeable_pr_stays_unmerged_while_stopped_also_after_a_restart(
    ran: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One mergeable pull request is not merged, also by a loop built afresh, until start."""
    _stop()
    for _restart in range(2):
        events: list[tuple[str, dict[str, object]]] = []
        _, timer = _build(loop=True, events=events)
        assert timer is not None
        timer.run_if_due()
        assert "merge pass" not in ran
        assert ("loop.merge", {"pass": "merged #1"}) not in events
    _start(monkeypatch)
    _, timer = _build(loop=True, events=[])
    assert timer is not None
    timer.run_if_due()
    assert "merge pass" in ran


def test_a_loop_started_while_stopped_picks_nothing_until_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """A loop the watch starts while the state is stopped reads an empty board until dev-org start."""
    _stop()
    events: list[tuple[str, dict[str, object]]] = []
    issue = BoardIssue(external_id="GH-1", title="ready work")
    hold = loop_control.StoppedHold(lambda kind, payload: events.append((kind, payload)))
    fetch = hold.picking(lambda: [issue])
    assert fetch() == []
    assert fetch() == []
    assert [kind for kind, _ in events] == ["loop.held_stopped"]
    _start(monkeypatch)
    assert fetch() == [issue]


def test_the_merge_step_wiring_imports_no_gateway() -> None:
    """The command's file leaves every GitHub part to the loop wiring (issue #3529)."""
    tree = ast.parse(pathlib.Path(merge_step_wiring.__file__).read_text())
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert imported
    assert not [name for name in imported if name.startswith("dev_org.adapters.gateway")]
    assert merge_step_wiring.branch_update_on is loop_merge_step.branch_update_on


def test_the_quality_measure_counts_no_shortcut_in_the_merge_step_wiring(tmp_path: Path) -> None:
    """The measure finds no shortcut line in the file, and still finds one in a file that keeps it."""
    source = pathlib.Path(merge_step_wiring.__file__)
    root = tmp_path / "dev_org"
    merge = root / "entries" / "commands" / "merge"
    merge.mkdir(parents=True)
    (root / "adapters" / "gateway").mkdir(parents=True)
    for name in (
        "__init__.py",
        "entries/__init__.py",
        "entries/commands/__init__.py",
        "entries/commands/merge/__init__.py",
        "adapters/__init__.py",
        "adapters/gateway/__init__.py",
        "adapters/gateway/service.py",
    ):
        (root / name).write_text("")
    (merge / source.name).write_text(source.read_text())
    # A command file of its own, beside the merge folder, keeps the old import.
    (root / "entries" / "commands" / "old_wiring.py").write_text(
        "from dev_org.adapters.gateway.service import GatewayService\n"
    )
    profile = quality_profile.load(source.parents[5])
    modules = {
        m["module"]: m
        for m in measure.measure(root, None, adapter=PythonAdapter(), profile=profile)["modules"]
    }
    assert modules["entries.commands.merge.merge_step_wiring"]["shortcut_lines"] == []
    assert modules["entries.commands.old_wiring"]["shortcut_lines"]
