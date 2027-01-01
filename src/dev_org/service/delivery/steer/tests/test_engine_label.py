"""The label ``engine:<name>`` sends an issue to the engine it names (issue #4473)."""

from __future__ import annotations

import pathlib
import threading
from typing import TYPE_CHECKING

import pytest
from tests import test_trajrl_place
from tests.test_board_loop import issue

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import parse_limits
from dev_org.entries.cli import engine_label
from dev_org.entries.commands import work
from dev_org.entries.commands.status import show_gather
from dev_org.entries.commands.status.tests import test_cli_show
from dev_org.entries.commands.work import engine_lanes_wiring
from dev_org.model.board.board import pick
from dev_org.model.names import labels
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, engine_choice, engine_facts

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]

rig = test_trajrl_place.rig  # the fixture: a checkout, a journal and the fake TrajRL program
ROOT = pathlib.Path(__file__).resolve().parents[6]
BOTH = "[lanes]\nclaude-code = 1\nopencode = 1\n"
STRICT = "[lane_rules.opencode]\nhighest_priority = 3\nmax_expected_files = 0\n"


@pytest.fixture
def settle(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    """Write the project's settings, with an empty attempts ledger beside them."""
    config = tmp_path / "config.toml"
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", config)
    monkeypatch.setattr(engine_facts, "engine_attempts_ledger", lambda: tmp_path / "attempts.jsonl")
    return lambda text: config.write_text(text, encoding="utf-8")


def _issue(number: str, *names: str) -> BoardIssue:
    return issue(
        number,
        labels=("type:delivery", "prio:1", "ready", *names),
        body=f"## Expected files\n- src/m{number}.py\n",
    )


def _look(tmp_path: pathlib.Path, *board: BoardIssue, looks: int = 1) -> tuple[dict[str, str], Events]:
    """Look with the real loop and the settings' lanes: each started issue's engine, and the trace."""
    events: Events = []

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    wired = engine_lanes_wiring.from_settings(on_event, tmp_path / "follow.jsonl", delivery_wiring)
    started: list[str] = []
    busy = threading.Event()  # never set: each delivery holds its lane until the look has filled them all

    def deliver(chosen: BoardIssue) -> None:
        started.append(chosen.external_id)
        busy.wait(timeout=1)

    BoardLoop(
        fetch=lambda: list(board),
        deliver=deliver,
        select_fn=engine_label.selecting(engine_label.hold_rule(), pick),
        on_event=on_event,
        max_concurrent=wired.width(4),
        engine_lanes=wired.lanes,
    ).run(max_cycles=looks, sleep=lambda _s: None, interval_s=0)
    return {number: wired.assignments.engines.get(number, "") for number in started}, events


def _skips(events: Events, number: str) -> list[str]:
    return [
        str(payload["reason"])
        for kind, payload in events
        if kind == "loop.skipped" and payload["external_id"] == number
    ]


def test_an_issue_starts_only_on_a_lane_of_the_engine_its_label_names(settle, tmp_path) -> None:
    """AC1: each label keeps to its engine and waits for it; an issue without one takes any lane."""
    settle(BOTH)
    opencode = [_issue("1", "engine:opencode"), _issue("2", "engine:opencode")]
    started, _ = _look(tmp_path, *opencode)
    assert started == {"1": "opencode"}
    started, _ = _look(tmp_path, _issue("1", "engine:claude-code"), _issue("2", "engine:claude-code"))
    assert started == {"1": "claude-code"}
    started, _ = _look(tmp_path, _issue("1", "engine:opencode"), _issue("2"))
    assert started == {"1": "opencode", "2": "claude-code"}


def test_a_waiting_issue_names_the_engine_it_waits_for(settle, tmp_path) -> None:
    """AC1: the reason names the busy engine, never a retry that is not there."""
    settle(BOTH)
    lanes = engine_lanes_wiring.from_settings(
        lambda *_: None, tmp_path / "follow.jsonl", delivery_wiring
    ).lanes
    assert lanes is not None
    pinned = _issue("1", "engine:opencode")
    assert lanes.wait_reason(pinned, []) is None
    assert lanes.wait_reason(pinned, ["opencode"]) == "it waits for a free opencode lane"
    assert lanes.wait_reason(_issue("2"), ["opencode"]) is None
    assert lanes.wait_reason(_issue("2"), ["opencode", "claude-code"]) == "it waits for a free engine lane"


@pytest.mark.parametrize("hub", ["[lanes]\nclaude-code = 1\n", ""])
def test_the_label_also_takes_a_lane_on_a_rented_place(rig, hub: str) -> None:
    """AC1: an OpenCode lane at TrajRL is an OpenCode lane, whether or not the hub counts its own."""
    path = pathlib.Path.home() / "config.toml"
    path.write_text(f"{path.read_text()}\n{hub}[lanes.trajrl]\nopencode = 1\n")
    lanes = engine_lanes_wiring.from_settings(
        lambda *_: None, rig.checkout / "follow.jsonl", delivery_wiring
    ).lanes
    assert lanes is not None
    pinned = _issue("1", "engine:opencode")
    assert lanes.assign(pinned, []) == "opencode@trajrl"
    assert lanes.assign(pinned, ["opencode@trajrl"]) is None
    assert lanes.assign(_issue("2", "engine:claude-code"), []) in {
        "claude-code",
        engine_lanes_wiring.HUB_LANE,
    }


def test_the_label_for_the_configured_engine_keeps_the_issue_there() -> None:
    """AC1: without lane counts, an unfinished attempt no longer moves a labelled issue."""
    choice = engine_choice.choose_engine(
        labels=("engine:opencode",),
        configured="opencode",
        attempts=[{"engine": "opencode", "outcome": "partial"}],
        claude_today=0,
        claude_cap=3,
    )
    assert choice.engine == "opencode"


FAULTS = [
    (("engine:gemini",), "engine:gemini names an engine without lanes"),
    (("engine:opencode", "engine:claude-code"), "more than one engine label"),
]


@pytest.mark.parametrize("lanes", [BOTH, ""])
@pytest.mark.parametrize(("names", "why"), FAULTS)
def test_the_loop_leaves_a_label_it_cannot_follow_and_says_why(
    settle, tmp_path, lanes: str, names: tuple[str, ...], why: str
) -> None:
    """AC2: the issue is not started, with or without lane counts, and the trace says why in one line."""
    settle(lanes)
    started, events = _look(tmp_path, _issue("13", *names), _issue("14"))
    assert list(started) == ["14"]
    [reason] = _skips(events, "13")
    assert why in reason
    assert "\n" not in reason


@pytest.fixture
def show(settle, monkeypatch, capsys):
    """Print ``dev-org show`` for one issue of the given labels, as one line of words."""
    test_cli_show.hold_story(monkeypatch)
    monkeypatch.setattr(show_gather, "_facts", lambda _store, _number: show_gather.Facts())
    settle(BOTH)

    def shown(*names: str) -> str:
        monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: _issue("13", *names))
        assert cli.main(["show", "13"]) == 0
        return " ".join(capsys.readouterr().out.split())

    return shown


@pytest.mark.parametrize(("names", "why"), FAULTS)
def test_show_says_why_a_label_cannot_be_followed(show, names: tuple[str, ...], why: str) -> None:
    """AC2: ``dev-org show`` gives the loop's own reason, and a label it can follow adds nothing."""
    reason = engine_label.hold_rule()(_issue("13", *names))
    assert reason is not None
    assert why in reason
    text = show(*names)
    assert f"engine {reason}" in text
    assert "state waiting: its engine label cannot be followed" in text
    assert "engine label" not in show("engine:opencode")


def test_the_loop_dev_org_work_builds_holds_a_label_it_cannot_follow(rig, monkeypatch) -> None:
    """AC2: the selection the real command wires leaves the issue out, on a hub without lane counts."""
    args = cli.build_parser().parse_args(["work", "--repo", "local:test", "--workspace", str(rig.checkout)])
    seen: dict[str, object] = {}
    monkeypatch.setattr(work, "BoardLoop", lambda **kwargs: seen.update(kwargs))
    events: Events = []

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    lanes = vars(work)["_wire_lanes"](args, parse_limits(""), 1, on_event)
    vars(work)["_build_loop"](args, list, lanes, work.upgrade.HubWatch(), on_event)
    skipped: list[str] = []
    chosen = seen["select_fn"]([_issue("1", "engine:gemini")], on_skip=lambda _i, why: skipped.append(why))
    assert chosen is None
    assert "engine:gemini" in skipped[0]


def test_the_label_wins_over_the_limits_but_not_over_the_daily_cap(settle, tmp_path, monkeypatch) -> None:
    """AC3: limits that refuse the issue are not asked; a spent day keeps it waiting."""
    settle(BOTH + STRICT + "[opencode]\nusd_per_day = 2.0\n")
    pinned = _issue("1", "engine:opencode")
    started, events = _look(tmp_path, pinned)
    assert started == {"1": "opencode"}
    [rule] = [payload["why"] for kind, payload in events if kind == "loop.engine_rule"]
    assert rule == "the issue is labelled engine:opencode, so no lane_rules limit is asked"

    monkeypatch.setattr(engine_facts.SpendTally, "spent", lambda _self, _day: 2.0)
    started, events = _look(tmp_path, pinned)
    assert started == {}
    assert "loop.engine_capped" in [kind for kind, _ in events]
    assert _skips(events, "1") == ["it waits for a free opencode lane"]


@pytest.mark.parametrize(("engine", "other"), [("opencode", "claude-code"), ("claude-code", "opencode")])
def test_a_labelled_issue_waits_for_its_engine_while_one_without_a_label_takes_the_free_lane(
    settle, tmp_path, engine: str, other: str
) -> None:
    """AC1: the second labelled issue never takes the other engine's lane, and the trace says why it waits."""
    settle(BOTH)
    board = [_issue("1", f"engine:{engine}"), _issue("2", f"engine:{engine}")]
    started, events = _look(tmp_path, *board, looks=2)
    assert started == {"1": engine}
    assert f"it waits for a free {engine} lane" in _skips(events, "2")
    started, _ = _look(tmp_path, *board, _issue("3"))
    assert started == {"1": engine, "3": other}


@pytest.mark.parametrize(("names", "why"), FAULTS)
def test_an_issue_held_for_its_label_starts_once_the_label_is_corrected(
    settle, tmp_path, names: tuple[str, ...], why: str
) -> None:
    """AC2: the trace names the label as what holds the issue, and correcting it is all that is needed."""
    settle(BOTH)
    started, events = _look(tmp_path, _issue("13", *names))
    assert started == {}
    [reason] = _skips(events, "13")
    assert why in reason
    started, events = _look(tmp_path, _issue("13", "engine:opencode"))
    assert started == {"13": "opencode"}
    assert _skips(events, "13") == []


def test_limits_let_an_issue_through_once_it_is_labelled_but_a_spent_day_does_not(
    settle, tmp_path, monkeypatch
) -> None:
    """AC3: the same issue waits without the label and starts with it, until the day's money is spent."""
    settle("[lanes]\nopencode = 1\n" + STRICT + "[opencode]\nusd_per_day = 2.0\n")
    started, _ = _look(tmp_path, _issue("1"))
    assert started == {}
    started, _ = _look(tmp_path, _issue("1", "engine:opencode"))
    assert started == {"1": "opencode"}
    monkeypatch.setattr(engine_facts.SpendTally, "spent", lambda _self, _day: 2.0)
    started, _ = _look(tmp_path, _issue("1", "engine:opencode"))
    assert started == {}


def test_the_engines_page_explains_the_label() -> None:
    """AC3: ``docs/engines.md`` says what the label does, when it is refused, and what it wins over."""
    page = (ROOT / "docs" / "engines.md").read_text(encoding="utf-8")
    section = page.split("## Send an issue to one engine with a label")[1].split("\n## ")[0]
    for words in (
        "engine:opencode",
        "engine:claude-code",
        "two engine labels",
        "wins over the limits",
        "cap",
    ):
        assert words in section


def test_the_fault_names_the_engines_that_have_lanes() -> None:
    """AC2: a reader of the reason sees which labels would work."""
    fault = labels.engine_label_fault({"engine:codex"}, {"opencode", "claude-code"})
    assert fault == (
        "its label engine:codex names an engine without lanes (engines with lanes: claude-code, opencode)"
    )
    assert labels.engine_label_fault({"ready"}, set()) is None
