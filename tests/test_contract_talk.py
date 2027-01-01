"""Experts on every side agree a contract change before coding (issue #1464)."""

from __future__ import annotations

from dev_org.core.plan.modules import contract_talk as ct
from dev_org.core.plan.modules.module_experts import ModuleExperts

USES = {
    "dev_org.adapters.agents": [],
    "dev_org.core": ["dev_org.adapters.agents:engine@1"],
    "dev_org.entries.tui": ["dev_org.adapters.agents:engine@1", "dev_org.foundation.state.forms"],
    "dev_org.adapters.gateway": ["dev_org.entries.tui:view@1"],
}


class FakeEngine:
    """Answers from a script per module; records starts and stops."""

    def __init__(self, script: dict[str, list[str]]) -> None:
        self.script = script
        self.started: list[str] = []
        self.stopped: list[str] = []

    def start(self, module: str, brief: str) -> object:
        del brief
        self.started.append(module)
        return module

    def answer(self, handle: object, question: str) -> str:
        del question
        replies = self.script[str(handle)]
        return replies.pop(0) if len(replies) > 1 else replies[0]

    def stop(self, handle: object) -> None:
        self.stopped.append(str(handle))


def _experts(engine: FakeEngine) -> ModuleExperts:
    return ModuleExperts(engine, lambda _e, _p: None, lambda: 0.0)


def _parties() -> ct.Parties:
    return ct.parties("dev_org.adapters.agents", "engine", 1, USES)


class FakeBoard:
    def __init__(self) -> None:
        self.comments: list[tuple[int, str]] = []
        self.labels: list[tuple[int, str]] = []
        self.issues: list[tuple[str, str, list[str]]] = []

    def create(self, title: str, body: str, labels: list[str]) -> int:
        self.issues.append((title, body, labels))
        return 2000 + len(self.issues)

    def board(self) -> ct.Board:
        return ct.Board(
            comment=lambda n, b: self.comments.append((n, b)),
            add_label=lambda n, label: self.labels.append((n, label)),
            create_issue=self.create,
        )


def test_a_contract_label_or_a_contracts_file_asks_for_a_discussion() -> None:
    assert ct.needs_talk({"labels": [{"name": "contract-change"}]})
    assert ct.needs_talk({"labels": []}, ["src/dev_org/adapters/agents/contracts/engine.md"])
    assert not ct.needs_talk({"labels": ["module:tui"]}, ["src/dev_org/entries/tui/app.py"])


def test_the_parties_are_the_provider_and_every_module_that_uses_the_contract() -> None:
    parties = _parties()
    assert parties.modules == ("dev_org.adapters.agents", "dev_org.core", "dev_org.entries.tui")


def test_each_affected_expert_is_started_once_and_stopped_afterwards() -> None:
    engine = FakeEngine(
        {
            "dev_org.adapters.agents": ["OBJECT draft one", "AGREE\nVersion: 2\nnew text"],
            "dev_org.core": ["OBJECT core needs a timeout", "AGREE"],
            "dev_org.entries.tui": ["AGREE"],
        }
    )
    experts = _experts(engine)
    outcome = ct.discuss(experts, _parties(), "Add a timeout to start()")
    assert sorted(engine.started) == ["dev_org.adapters.agents", "dev_org.core", "dev_org.entries.tui"]
    assert sorted(engine.stopped) == sorted(engine.started)
    assert experts.running() == []
    assert outcome.agreed
    assert outcome.rounds == 2
    assert outcome.version == 2


def test_agreement_posts_the_proposal_and_files_one_issue_per_module_provider_first() -> None:
    engine = FakeEngine(
        {
            "dev_org.adapters.agents": [
                "AGREE\nVersion: 2\nContract text.\nConsumers: pass timeout.\nTests: test_engine_contract.",
            ],
            "dev_org.core": ["AGREE"],
            "dev_org.entries.tui": ["AGREE"],
        }
    )
    fake = FakeBoard()
    outcome = ct.settle(_experts(engine), _parties(), 1464, "Add a timeout", fake.board())
    assert outcome.agreed
    assert outcome.rounds == 1
    assert fake.labels == []
    ((number, body),) = fake.comments
    assert number == 1464
    assert "dev_org.adapters.agents:engine@2" in body
    assert "Tests: test_engine_contract." in body
    assert [labels for _t, _b, labels in fake.issues] == [["module:agents"], ["module:core"], ["module:tui"]]
    provider_body = fake.issues[0][1]
    assert "## Depends on" not in provider_body
    assert "@2" in provider_body
    for _title, body, _labels in fake.issues[1:]:
        assert "## Depends on\n\n- #2001" in body
        assert "## Acceptance criteria" in body


def test_lasting_disagreement_stops_after_three_rounds_and_asks_a_human() -> None:
    engine = FakeEngine(
        {
            "dev_org.adapters.agents": ["AGREE\nVersion: 2\nDraft."],
            "dev_org.core": ["OBJECT\nCore cannot pass a timeout.\n\nMore detail."],
            "dev_org.entries.tui": ["AGREE\nFine for the view."],
        }
    )
    fake = FakeBoard()
    outcome = ct.settle(_experts(engine), _parties(), 1464, "Add a timeout", fake.board())
    assert not outcome.agreed
    assert outcome.rounds == ct.MAX_ROUNDS
    assert fake.labels == [(1464, "needs:human")]
    assert fake.issues == []
    ((_n, body),) = fake.comments
    assert "**dev_org.core:** OBJECT\nCore cannot pass a timeout." in body
    assert "More detail" not in body
    assert sorted(engine.stopped) == ["dev_org.adapters.agents", "dev_org.core", "dev_org.entries.tui"]
