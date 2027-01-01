"""Module experts are started on demand, answer, and stop when idle (issue #1032)."""

from __future__ import annotations

from dev_org.core.plan.modules.module_experts import ModuleExperts, expert_brief, module_of


class FakeEngine:
    """An engine double that records starts, questions and stops."""

    def __init__(self) -> None:
        self.started: list[tuple[str, str]] = []
        self.stopped: list[object] = []

    def start(self, module: str, brief: str) -> object:
        self.started.append((module, brief))
        return f"session-{module}"

    def answer(self, handle: object, question: str) -> str:
        return f"{handle} says: use the public contract for {question!r}"

    def stop(self, handle: object) -> None:
        self.stopped.append(handle)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _experts() -> tuple[ModuleExperts, FakeEngine, Clock, list[tuple[str, dict[str, object]]]]:
    engine = FakeEngine()
    clock = Clock()
    events: list[tuple[str, dict[str, object]]] = []
    experts = ModuleExperts(engine, lambda kind, data: events.append((kind, data)), clock, idle_stop_s=60)
    return experts, engine, clock, events


def test_a_question_starts_the_expert_from_its_module_and_is_traced() -> None:
    experts, engine, _clock, events = _experts()

    answer = experts.ask("core", "tui", "how do I read the board order?")

    assert "session-tui" in answer
    assert engine.started[0][0] == "tui"
    assert "src/dev_org/entries/tui/AGENTS.md" in engine.started[0][1]
    assert [kind for kind, _ in events] == [
        "module_expert.started",
        "module_expert.question",
        "module_expert.answer",
    ]
    assert events[1][1]["question"] == "how do I read the board order?"
    assert events[2][1]["answer"] == answer


def test_a_second_question_reuses_the_running_expert() -> None:
    experts, engine, _clock, _events = _experts()

    experts.ask("core", "tui", "one")
    experts.ask("core", "tui", "two")

    assert len(engine.started) == 1
    assert experts.running() == ["tui"]


def test_an_idle_expert_is_stopped_and_a_busy_one_is_kept() -> None:
    experts, engine, clock, events = _experts()
    experts.ask("core", "tui", "q")
    clock.now += 30
    experts.ask("core", "state", "q")
    clock.now += 40

    stopped = experts.stop_idle()

    assert stopped == ["tui"]
    assert engine.stopped == ["session-tui"]
    assert experts.running() == ["state"]
    assert ("module_expert.stopped", {"module": "tui", "reason": "idle"}) in events


def test_a_stopped_expert_starts_again_on_the_next_question() -> None:
    experts, engine, clock, _events = _experts()
    experts.ask("core", "tui", "q")
    clock.now += 100
    experts.stop_idle()

    experts.ask("core", "tui", "again")

    assert [module for module, _ in engine.started] == ["tui", "tui"]


def test_stop_all_stops_every_expert() -> None:
    experts, engine, _clock, _events = _experts()
    experts.ask("core", "tui", "q")
    experts.ask("core", "state", "q")

    experts.stop_all()

    assert experts.running() == []
    assert sorted(map(str, engine.stopped)) == ["session-state", "session-tui"]


def test_a_read_of_another_modules_code_is_recorded() -> None:
    experts, _engine, _clock, events = _experts()

    crossed = experts.record_read("core", "src/dev_org/entries/tui/app.py")

    assert crossed
    assert events == [
        (
            "module_boundary.read",
            {"reader": "core", "module": "tui", "path": "src/dev_org/entries/tui/app.py"},
        )
    ]


def test_a_read_inside_the_own_module_or_outside_modules_is_not_recorded() -> None:
    experts, _engine, _clock, events = _experts()

    assert not experts.record_read("tui", "src/dev_org/entries/tui/app.py")
    assert not experts.record_read("tui", "README.md")
    assert not experts.record_read("tui", "src/dev_org/cli.py")
    assert events == []


def test_module_of_and_brief() -> None:
    assert module_of("src/dev_org/entries/tui/app.py") == "tui"
    assert module_of("src/dev_org/cli.py") is None
    assert "src/dev_org/foundation/state/" in expert_brief("state")
