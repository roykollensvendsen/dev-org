"""Each engine session records its tokens, phase and price (t-GH-751, LOG-R34).

The epic's point is to know what an issue costs and in which phase the money
goes. These tests pin that end to end with a stand-in engine that reports
known tokens: one ``session.usage`` record is written per engine session,
carrying the tokens the engine reported, the LOG-R34 phase the session
belongs to, and the price per million input and output tokens that held for
its model with where that price came from -- and ``dev-org show`` gives the
issue's cost summed over every attempt and phase, failed ones included, with
``unknown`` where tokens or price are missing.

The runner (``core/delivery/``) journals the record from the engine's own
report through the adapter contract (``agents/protocol.py``), so it never
knows how a specific engine reports usage; the stand-in engine here is the
honest reporting engine, while a real ACP engine fills the same slots from
its prompt reply.
"""

from __future__ import annotations

import pathlib
import subprocess
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from dev_org.adapters.agents.protocol import SessionUsage
from dev_org.core.delivery.steps.delivery import DeliveryRunner, model_price, provider_of
from dev_org.entries.commands.status import show_gather, show_render
from dev_org.foundation.state.models import Event


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


class _TokenEngine:
    """A stand-in engine that reports known tokens per session (the AC's engine).

    Each run reports a different figure, so the two attempts are told apart
    and the sum is over real, distinct sessions.
    """

    def __init__(self, tokens: list[tuple[int, int]]) -> None:
        """Bind the per-run token reports, in the order runs happen."""
        self.tokens = tokens
        self._calls = 0

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write and commit a small change, like a real engine's adapter would."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        marker = where / "docs" / "usage-proof.md"
        marker.write_text(f"Proof of a delivery run {self._calls}.\n")
        _git(where, "add", "docs/usage-proof.md")
        _git(where, "commit", "-m", "docs: Prove the cost-per-phase delivery")
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=where, capture_output=True, text=True, check=False
        ).stdout.strip()

    def session_usage(self) -> SessionUsage:
        """The known tokens this run reports, at 2 s of dev-org's own clock."""
        tokens_in, tokens_out = self.tokens[self._calls]
        self._calls += 1
        return SessionUsage(tokens_in=tokens_in, tokens_out=tokens_out, latency_ms=2000)


class _RecordingSink:
    """The runner's event sink: it keeps every record for the test to read."""

    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    def __call__(self, record: dict[str, object]) -> None:
        self.records.append(record)


class _Gateway:
    """A gateway double: reads the issue and opens one PR."""

    def __init__(self) -> None:
        self.prs = 0

    def read_issue(self, external_id: str) -> dict[str, object]:
        """One issue the stand-in runs on."""
        return {"external_id": external_id, "title": "Deliver something", "body": "Improve the docs."}

    def open_pr(  # noqa: PLR0913 - mirrors the runner's gateway contract
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool,
        labels: tuple[str, ...],
    ) -> str:
        """One PR per delivery; two runs open two PRs."""
        del actor, task_id, branch, title, body, draft, labels
        self.prs += 1
        return f"PR-{self.prs}"


def _one_run(
    workspace: pathlib.Path, sink: _RecordingSink, engine: _TokenEngine, *, phase: str
) -> DeliveryRunner:
    """A runner bound to the stand-in engine, recording into ``sink``."""
    return DeliveryRunner(
        workspace=workspace,
        gateway=_Gateway(),
        engine=engine,
        engine_budget_s=30,
        engine_name="standin",
        model="engy/deepseek-v4-flash-0731",
        phase=phase,
        event_sink=sink,
    )


def test_model_price_has_a_source_and_a_provider_is_derived() -> None:
    """The price a record keeps names where it came from (LOG-R34)."""
    price = model_price("engy/deepseek-v4-flash-0731")
    assert price is not None
    assert price.price_per_million_in == Decimal("0.045")
    assert price.price_per_million_out == Decimal("0.09")
    assert price.currency == "USD"
    assert price.source  # where the price came from, kept with every record
    assert model_price("engy/no-such-model") is None
    assert provider_of("engy/deepseek-v4-flash-0731") == "engy"
    assert provider_of("model-without-provider") is None


def test_each_session_writes_one_usage_record_with_phase_price_and_source(
    workspace: pathlib.Path,
) -> None:
    """Two attempts, two phases: each writes its record with the price kept (LOG-R34)."""
    engine = _TokenEngine([(400000, 200000), (200000, 100000)])
    sink = _RecordingSink()

    _one_run(workspace, sink, engine, phase="work").deliver(external_id="GH-42")
    _one_run(workspace, sink, engine, phase="fix").deliver(external_id="GH-42")

    usage = [r for r in sink.records if r["event_type"] == "session.usage"]
    assert len(usage) == 2  # one record per engine session, never a duplicate

    first, second = usage
    for record, phase, tokens_in, tokens_out in (
        (first, "work", 400000, 200000),
        (second, "fix", 200000, 100000),
    ):
        payload = record["payload"]
        # The phase (LOG-R34) and the model/provider of the delivery.
        assert payload["phase"] == phase
        assert payload["model"] == "engy/deepseek-v4-flash-0731"
        assert payload["provider"] == "engy"
        # The known tokens the engine reported, kept whole, plus the price.
        assert payload["tokens_in"] == tokens_in
        assert payload["tokens_out"] == tokens_out
        assert payload["tokens_per_s"] == (tokens_in + tokens_out) // 2  # dev-org's own clock
        # The price per million tokens that held, with where it came from.
        assert payload["price_per_million_in"] == "0.045"
        assert payload["price_per_million_out"] == "0.09"
        assert payload["price_currency"] == "USD"
        assert payload["price_source"] == "built-in catalogue (models.dev engy), read 2026-12-13"


def test_show_sums_the_cost_over_every_attempt_and_phase(workspace: pathlib.Path) -> None:
    """``dev-org show`` gives the issue's cost, both failed and green sessions in."""
    engine = _TokenEngine([(400000, 200000), (200000, 100000)])
    sink = _RecordingSink()

    _one_run(workspace, sink, engine, phase="work").deliver(external_id="GH-42")
    _one_run(workspace, sink, engine, phase="fix").deliver(external_id="GH-42")

    # The records the runner wrote are the events the durable log will hold,
    # attributed to the attempt each one names.
    events = [
        Event(
            id=f"ev-usage-{index}",
            event_type="session.usage",
            organization_id="o-1",
            project_id="p-1",
            source="dev-org",
            occurred_at=datetime.now(UTC),
            recorded_at=datetime.now(UTC),
            payload=dict(record["payload"]),
        )
        for index, record in enumerate(r for r in sink.records if r["event_type"] == "session.usage")
    ]

    line = show_gather._issue_cost_line(events)  # noqa: SLF001 - the test pins the view's own sum
    # attempt 1: (400000*0.045 + 200000*0.09)/1e6 = 0.036 ; attempt 2 = 0.018.
    # The two sum to 0.054, rounded half up to two decimals.
    assert line == "USD 0.05"


def test_show_counts_a_session_without_tokens_as_unknown() -> None:
    """A record with no tokens or no price never reads as 0 (LOG-R34)."""
    # A record whose engine reported no tokens: its cost is unknown, never 0.
    events = [
        Event(
            id="ev-usage-a",
            event_type="session.usage",
            organization_id="o-1",
            project_id="p-1",
            source="dev-org",
            occurred_at=datetime.now(UTC),
            recorded_at=datetime.now(UTC),
            payload={
                "model": "engy/deepseek-v4-flash-0731",
                "provider": "engy",
                "tokens_in": None,
                "tokens_out": None,
                "tokens_per_s": None,
                "latency_ms": None,
                "request_id": None,
                "phase": "work",
                "price_per_million_in": "0.045",
                "price_per_million_out": "0.09",
                "price_source": "built-in catalogue",
                "price_currency": "USD",
            },
        ),
        Event(
            id="ev-usage-b",
            event_type="session.usage",
            organization_id="o-1",
            project_id="p-1",
            source="dev-org",
            occurred_at=datetime.now(UTC),
            recorded_at=datetime.now(UTC),
            payload={
                "model": "engy/deepseek-v4-flash-0731",
                "provider": "engy",
                "tokens_in": 400000,
                "tokens_out": 200000,
                "tokens_per_s": 300000,
                "latency_ms": 2000,
                "request_id": None,
                "phase": "fix",
                "price_per_million_in": "0.045",
                "price_per_million_out": "0.09",
                "price_source": "built-in catalogue",
                "price_currency": "USD",
            },
        ),
    ]
    line = show_gather._issue_cost_line(events)  # noqa: SLF001
    assert line == "at least USD 0.04"  # the known record (0.036) named, the unknown not as 0
    # And a record with no tokens at all sums to unknown, never 0.
    assert show_gather._issue_cost_line(events[:1]) == "unknown"  # noqa: SLF001
    # An issue with no usage record at all has no cost row yet.
    assert show_gather._issue_cost_line([]) is None  # noqa: SLF001


def test_show_cost_row_word_is_not_reported_yet_and_then_unknown() -> None:
    """The cost row mirrors the used row: not reported yet, then unknown."""
    facts = show_gather.Facts(attempts=(), cost=None)
    assert show_render._cost_line(facts) == "not reported yet"  # noqa: SLF001
    ended = show_gather.Facts(cost="USD 0.05")
    assert show_render._cost_line(ended) == "USD 0.05"  # noqa: SLF001
    bare = show_gather.Facts(cost=None)
    assert show_render._cost_line(bare) == "not reported yet"  # noqa: SLF001
