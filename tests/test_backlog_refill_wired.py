"""Issue #1531: the idle lane refills the ready stock from the open epics.

Issue #1520 added the refill's choice to the core, but nothing called it.
These tests show the step reaching its target with a fake board, source and
gateway, the source dropping a slice main already holds, and ``dev-org work
--loop`` reaching the refill when a look picks nothing.
"""

from __future__ import annotations

import argparse
import json
import threading
from typing import TYPE_CHECKING, Any

from dev_org import board_wiring, engine_facts, service
from dev_org.agents import groom_proposer
from dev_org.agents.refill_source import Drafted, RefillSource, RefillStep
from dev_org.commands import refill_wiring, work
from dev_org.core import loop_handover
from dev_org.core.backlog_refill import REFILL_EVENT, Candidate, DraftMend
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.limits import parse_limits
from dev_org.loop_wiring import merge_pass
from dev_org.loop_wiring.refill_step import idle_refill_step

if TYPE_CHECKING:
    import pytest


def body(path: str) -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )


def epic() -> BoardIssue:
    return BoardIssue("7", "An epic", labels=frozenset({"type:epic"}), body="The outcome.")


def ready(number: str, path: str) -> BoardIssue:
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(number, f"issue {number}", labels=labels, body=body(path))


def slice_(n: int) -> Candidate:
    return Candidate(epic="7", title=f"Slice {n}", body=body(f"src/s{n}.py"), priority=2)


class Source:
    def __init__(self, drafted: Drafted) -> None:
        self.drafted = drafted
        self.calls: list[list[str]] = []

    def __call__(self, epics: Any) -> Drafted:
        self.calls.append([e.external_id for e in epics])
        return self.drafted


class Gateway:
    def __init__(self) -> None:
        self.filed: list[Candidate] = []

    def __call__(self, candidate: Candidate) -> str:
        self.filed.append(candidate)
        return str(100 + len(self.filed))


def step(source: Source, gateway: Gateway, events: list[tuple[str, dict[str, object]]]) -> RefillStep:
    return RefillStep(
        source=source,
        file_issue=gateway,
        emit=lambda kind, payload: events.append((kind, payload)),
        lanes=lambda: 2,
    )


def test_a_short_stock_is_refilled_to_twice_the_lanes() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    source, gateway = Source(Drafted(tuple(slice_(n) for n in range(1, 6)))), Gateway()
    board = [epic(), ready("1", "src/a.py")]

    filed = step(source, gateway, events)(board)

    assert source.calls == [["7"]]
    assert filed == ["101", "102", "103"]  # one free ready issue plus three makes four
    assert [c.title for c in gateway.filed] == ["Slice 1", "Slice 2", "Slice 3"]
    assert all({"ready", "type:delivery", "prio:2"} <= c.labels for c in gateway.filed)
    [(kind, payload)] = events
    assert kind == REFILL_EVENT
    assert payload["target"] == 4


def test_the_step_sends_a_failing_draft_back_to_the_engine_once() -> None:
    """Issue #2291: the engine's second draft is filed; the trace keeps the first fault."""
    events: list[tuple[str, dict[str, object]]] = []
    briefs: list[str] = []
    fixed = json.dumps([{"epic": "7", "title": "Slice 1", "body": body("src/s1.py")}])

    def ask(brief: str) -> str:
        briefs.append(brief)
        return f"```json\n{fixed}\n```"

    bare = Candidate(epic="7", title="Slice 1", body="## Why\n\nNo criteria.\n", priority=2)
    engine = RefillSource(ask=ask, module_map=lambda: "")
    refill_step = step(Source(Drafted((bare,))), Gateway(), events)
    refill_step.mend = DraftMend(redraft=engine.redraft)

    assert refill_step([epic()]) == ["101"]
    assert len(briefs) == 1
    [(_, payload)] = events
    redrafted: Any = payload["redrafted"]
    assert len(redrafted) == 1
    assert redrafted[0]["fault"] in briefs[0]


def test_a_full_stock_never_asks_the_source() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    source, gateway = Source(Drafted((slice_(1),))), Gateway()
    board = [epic()] + [ready(str(n), f"src/r{n}.py") for n in range(1, 5)]

    assert step(source, gateway, events)(board) == []
    assert source.calls == []
    assert gateway.filed == []
    assert events == []


def test_a_slice_whose_new_file_is_on_main_is_named_as_already_done() -> None:
    answer = (
        "```json\n"
        + json.dumps(
            [
                {
                    "epic": 7,
                    "title": "Done one",
                    "priority": 2,
                    "creates": ["src/old/"],
                    "body": body("src/old/x.py"),
                },
                {
                    "epic": 7,
                    "title": "New one",
                    "priority": 2,
                    "creates": ["src/new.py"],
                    "body": body("src/new.py"),
                },
            ]
        )
        + "\n```\n"
    )
    source = RefillSource(
        ask=lambda _p: answer, module_map=lambda: "map", exists_on_main=lambda p: p == "src/old/"
    )
    events: list[tuple[str, dict[str, object]]] = []
    gateway = Gateway()
    refill_step = RefillStep(
        source=source, file_issue=gateway, emit=lambda k, p: events.append((k, p)), lanes=lambda: 1
    )

    refill_step([epic()])

    assert [c.title for c in gateway.filed] == ["New one"]
    [(kind, payload)] = events
    assert kind == REFILL_EVENT
    assert payload["already_done"] == [{"epic": "7", "title": "Done one"}]


def test_dev_org_work_loop_reaches_the_refill_when_a_look_picks_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    created: list[dict[str, object]] = []
    briefs: list[str] = []
    built: list[BoardLoop] = []
    answer = (
        "```json\n"
        + json.dumps(
            [
                {
                    "epic": 7,
                    "title": "First slice",
                    "priority": 2,
                    "creates": ["src/first.py"],
                    "body": body("src/first.py"),
                }
            ]
        )
        + "\n```\n"
    )

    class Board:
        def create_issue(self, **kwargs: object) -> str:
            created.append(kwargs)
            return "200"

        def issue_comments(self, _external_id: str) -> list[str]:
            return []

        def add_issue_comment(self, _external_id: str, _body: str) -> None:
            return None

    def ask(prompt: str) -> str:
        briefs.append(prompt)
        return answer

    def loop_from_the_command(**kwargs: Any) -> BoardLoop:
        loop = BoardLoop(fetch=kwargs["fetch"], deliver=lambda _i: None, on_event=kwargs["on_event"])
        built.append(loop)
        return loop

    def one_cycle(_args: argparse.Namespace, loop: BoardLoop) -> int:
        loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
        return 0

    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [epic()])
    monkeypatch.setattr(
        merge_pass, "loop_event_sink", lambda: lambda kind, payload: events.append((kind, payload))
    )
    monkeypatch.setattr(service, "BoardLoop", loop_from_the_command)
    monkeypatch.setattr(work, "_ready_limits", lambda: parse_limits(""))
    monkeypatch.setattr(work, "_groom_board", lambda _repo: Board())
    monkeypatch.setattr(groom_proposer, "claude_print", ask)
    monkeypatch.setattr(engine_facts, "claude_print", lambda _p: "")
    monkeypatch.setattr(work, "_run_loop", one_cycle)
    monkeypatch.setattr(loop_handover, "claim", lambda: None)
    monkeypatch.setattr("dev_org.agents.refill_source.on_main", lambda _p: False)

    args = argparse.Namespace(
        dry_run=False, repo="owner/repo", loop=True, interval=0, max_concurrent=None, max_cycles=1
    )
    work.work(args)
    for thread in threading.enumerate():
        if thread.name == "dev-org-refill":  # the draft runs beside the loop (issue #2542)
            thread.join(timeout=5)

    assert built
    assert "Epic #7: An epic" in briefs[0]
    assert [c["title"] for c in created] == ["First slice"]
    assert any(kind == REFILL_EVENT for kind, _ in events)


def test_the_command_hands_the_refill_every_open_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #3001: the pick list leaves out an issue being delivered, yet a draft must not repeat it."""
    events: list[tuple[str, dict[str, object]]] = []
    drafted = json.dumps([{"epic": 7, "title": "Repeat", "creates": [], "body": body("src/s1.py")}])
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [epic(), ready("5", "src/s1.py")])
    monkeypatch.setattr(groom_proposer, "claude_print", lambda _p: f"```json\n{drafted}\n```")
    monkeypatch.setattr(refill_wiring, "in_background", lambda step: step)
    loop = BoardLoop(
        fetch=list, deliver=lambda _i: None, on_event=lambda kind, payload: events.append((kind, payload))
    )
    loop.select_fn = lambda _issues, **_kwargs: None
    work.wire_steps(loop, "owner/repo")

    loop.select_fn([epic()], running_files=[])

    [payload] = [payload for kind, payload in events if kind == REFILL_EVENT]
    assert payload["filed"] == []
    assert payload["passed_over"] == [
        {"epic": "7", "title": "Repeat", "why": "open issue #5 already covers its files"}
    ]


def test_the_idle_refill_step_hands_the_engine_the_spec_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #4310: the specification the command reads reaches the brief the engine sees."""
    briefs: list[str] = []
    answer = json.dumps([{"epic": "7", "title": "Slice 1", "creates": [], "body": body("src/s1.py")}])
    spec = "**R3.** Anyone can take a tool that still stands as taken by another person.\n"
    epic_body = "Done when: R3.\n"
    spec_epic = BoardIssue("7", "Borrowing", labels=frozenset({"type:epic"}), body=epic_body)

    class Loop:
        def __init__(self) -> None:
            self.events: list[tuple[str, dict[str, object]]] = []

        def on_event(self, kind: str, payload: dict[str, object]) -> None:
            self.events.append((kind, payload))

        max_concurrent = 1

    class Board:
        def __init__(self) -> None:
            self.filed: list[Candidate] = []

        def create_issue(self, **kwargs: object) -> str:
            self.filed.append(kwargs["title"])
            return "300"

        def read_issue_raw(self, number: int) -> dict[str, object]:
            return {"number": number}

    monkeypatch.setattr(
        groom_proposer, "claude_print", lambda brief: briefs.append(brief) or f"```json\n{answer}\n```"
    )
    step = idle_refill_step(
        Loop(), Board, lambda: [spec_epic], (lambda: "map", lambda: spec, list)
    )

    assert step([spec_epic]) == ["300"]
    assert "The specification, the requirements these epics name:" in briefs[0]
    assert "Anyone can take a tool" in briefs[0]


def test_an_unreadable_board_files_nothing() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    gateway = Gateway()

    def unreadable() -> list[BoardIssue]:
        message = "cannot read the board"
        raise RuntimeError(message)

    refill_step = step(Source(Drafted((slice_(1),))), gateway, events)
    refill_step.read_open = unreadable

    assert refill_step([epic()]) == []
    assert gateway.filed == []
    assert events == [("backlog.refill_failed", {"error": "cannot read the board"})]


def test_a_slow_refill_never_holds_up_the_pick() -> None:
    """Issue #2542: the pick returns while the draft still runs, and only one draft runs at once."""
    release, done = threading.Event(), threading.Event()
    calls: list[list[str]] = []

    def slow_step(_issues: object, files: list[str]) -> None:
        calls.append(files)
        release.wait(timeout=5)
        done.set()

    step = refill_wiring.in_background(slow_step)
    step([], ["a.py"])
    step([], ["b.py"])
    assert not done.is_set()
    release.set()
    assert done.wait(timeout=5)
    assert calls == [["a.py"]]
