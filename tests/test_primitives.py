"""Delivery-step primitives: pick, node, model, and a composed recipe (t-GH-208).

Epic #198 phases 3-4: dev-org's operations are exposed as low-level,
composable primitives - task x node x model - each doing one verifiable thing
that an operator can run directly and a higher-level flow composes into a full
delivery. This file proves each primitive alone (the ``node`` and ``model``
commands, and the ``--node``/``--model`` flags' concrete refusal of unknown
values) and at least one composed recipe: board-pick → chosen node → chosen
model → run, whose recorded session-start carries the chosen node and model
rather than the config default.
"""

from __future__ import annotations

import argparse

from dev_org import cli
from dev_org.adapters.gateway.service import OperationJournal
from dev_org.model.board.board import BoardIssue, eligible, select
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, engine_facts
from dev_org.service.delivery.attempts import dispatch, node_work
from dev_org.service.hosts import board_wiring

# -- the pick primitive -------------------------------------------------------


def test_board_pick_reports_the_reason_for_an_ineligible_issue() -> None:
    """``eligible``/``select`` are the inspectable pick primitive (#208).

    The pick is the existing board selection made inspectable: an eligible
    issue is returned with no reason, an ineligible one names why it waits, so
    an operator can see the choice and the reason before composing a delivery.
    """
    epic = BoardIssue(external_id="77", title="An epic", labels=frozenset({"type:epic"}))
    assert eligible(epic) == "it is an epic, not a delivery"
    clear = BoardIssue(
        external_id="78",
        title="Ready",
        labels=frozenset({"prio:1", "ready"}),
        body="Expected files\n- src/dev_org/model/board/board.py",
    )
    assert eligible(clear) is None
    picked = select([epic, clear])
    assert picked is not None
    assert picked.external_id == "78"


# -- the node and model primitives --------------------------------------------


def test_node_lists_all_three_dispatch_nodes(capsys) -> None:
    """``dev-org node`` lists local, targon, hippius and how each runs."""
    ns = cli.build_parser().parse_args(["node"])
    code = cli.node(ns)
    captured = capsys.readouterr().out
    assert code == 0
    assert "3 dispatch node(s)" in captured
    for name in ("local", "targon", "hippius"):
        assert name in captured


def test_node_refuses_an_unknown_value_with_a_concrete_diagnostic(capsys) -> None:
    """A typoed ``--node`` is refused, never silently run on a default."""
    ns = cli.build_parser().parse_args(["node", "--node", "mars"])
    code = cli.node(ns)
    captured = capsys.readouterr().out
    assert code == 1
    assert "unknown node 'mars'" in captured
    for name in ("local", "targon", "hippius"):
        assert name in captured


def test_node_drill_down_names_what_a_remote_delivery_requires(capsys) -> None:
    """``dev-org node --node targon`` says a targon delivery needs an ssh transport."""
    ns = cli.build_parser().parse_args(["node", "--node", "targon"])
    code = cli.node(ns)
    captured = capsys.readouterr().out
    assert code == 0
    assert "targon" in captured
    assert "ssh" in captured


def test_model_states_the_choice_rule(capsys) -> None:
    """``dev-org model`` states the resolution and the nodes it applies to."""
    ns = cli.build_parser().parse_args(["model"])
    code = cli.model(ns)
    captured = capsys.readouterr().out
    assert code == 0
    assert "--model" in captured
    for name in ("local", "targon", "hippius"):
        assert name in captured


def test_model_refuses_an_unknown_node(capsys) -> None:
    """A malformed ``--node`` on the model command is refused with a diagnostic."""
    ns = cli.build_parser().parse_args(["model", "--node", "nope"])
    code = cli.model(ns)
    captured = capsys.readouterr().out
    assert code == 1
    assert "unknown node 'nope'" in captured


# -- a chosen model and node are used and recorded, not the config default ----


def _record_start(captured: dict, start: dict) -> None:
    """Record the session-start a delivery would have written (the entry stub)."""
    captured.setdefault("start", start)


def _stub_delivery(monkeypatch, tmp_path) -> dict:
    """Stub the delivery entry's heavy machinery; capture the chosen model/node."""
    captured: dict = {}
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    monkeypatch.setattr(settings, "read_key", staticmethod(lambda _name: "1234"))

    class _Gateway:
        def __init__(self, **_: object) -> None:
            pass

    class _Adapter:
        def __init__(self, **kwargs: object) -> None:
            captured["adapter_model"] = kwargs.get("model")

    class _Runner:
        def __init__(self, **kwargs: object) -> None:
            captured["runner_engine"] = kwargs["engine"]

        def deliver(self, *, external_id: str, attempt_id: str) -> dict[str, object]:
            del attempt_id
            return {"external_id": external_id, "pr": 1, "branch": "devorg-t-GH-208-fix"}

    monkeypatch.setattr(board_wiring, "GitHubAdapter", _Gateway)
    monkeypatch.setattr(engine_facts, "opencode_adapter", lambda: _Adapter)
    monkeypatch.setattr(delivery_wiring, "DeliveryRunner", _Runner)
    monkeypatch.setattr(
        cli,
        "record_session_start",
        lambda start, durable=None: _record_start(captured, start),  # noqa: ARG005 - the durable sink is the entry's concern, not the stub's
    )
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", lambda **_: None)
    # A fresh durable lease per test, so a prior run's claim does not refuse
    # this one (the durable claim persists across tests in a shared database).
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(OperationJournal))
    monkeypatch.setattr(
        dispatch,
        "_remote_engine",
        staticmethod(lambda *, delegate, node_id: _RemoteMarker(node_id)),  # noqa: ARG005 - signature must match the entry's call
    )
    # A deterministic resolver standing in for the project settings' model, so
    # the test can tell the passed model from the settings model.
    monkeypatch.setattr(settings, "engine_model", lambda: "config-default-model")
    # A deterministic engine key so the entry's readiness check passes for any
    # model (t-GH-436); the entry only needs it to be present to proceed.
    monkeypatch.setattr(
        settings,
        "resolve_engine_key",
        lambda _model: settings.EngineKey(name="TEST_API_KEY", value="sk-test"),
    )
    return captured


class _RemoteMarker:
    def __init__(self, node_id: str) -> None:
        self.node_id = node_id
        self.engine_name = "acp"


def test_a_chosen_model_is_recorded_instead_of_the_config_default(monkeypatch, tmp_path) -> None:
    """A chosen model is used and recorded, not the project settings' model."""
    captured = _stub_delivery(monkeypatch, tmp_path)
    args = argparse.Namespace(
        workspace=str(tmp_path), repo="owner/repo", node="local", model="my-model", command="deliver"
    )
    code = cli._run_delivery(args, external_id="GH-208")  # noqa: SLF001 - entry test
    assert code == 0
    assert captured["adapter_model"] == "my-model"
    assert captured["start"]["model"] == "my-model"


def test_the_composed_recipe_pick_node_model_run_records_both(monkeypatch, tmp_path) -> None:
    """board-pick → chosen node → chosen model → run records node and model."""
    # 1. pick the next eligible issue (the board primitive).
    picked = select(
        [
            BoardIssue(
                external_id="208",
                title="Primitives",
                labels=frozenset({"prio:1", "ready"}),
                body="Expected files\n- src/dev_org/core/board.py",
            ),
            BoardIssue(external_id="209", title="Epic", labels=frozenset({"type:epic"})),
        ]
    )
    assert picked is not None
    assert picked.external_id == "208"

    # 2.-4. run the chosen issue on a chosen node with a chosen model.
    captured = _stub_delivery(monkeypatch, tmp_path)
    monkeypatch.setenv("DEVORG_REMOTE_DISPATCH", "on")  # rented nodes are off by default (#292)
    args = argparse.Namespace(
        workspace=str(tmp_path),
        repo="owner/repo",
        node="targon",
        model="chosen-model",
        command="work",
    )
    code = cli._run_delivery(args, external_id=picked.external_id)  # noqa: SLF001 - entry test
    assert code == 0
    # The session really ran on the chosen node: the remote engine was selected,
    # its work checked on the hub before any push (DEL-R57, issue #6839).
    checked = captured["runner_engine"]
    assert isinstance(checked, node_work.CheckedNodeEngine)
    assert isinstance(checked.engine, _RemoteMarker)
    assert checked.engine.node_id == "targon"
    # The chosen node and model are recorded with the delivery, not defaults.
    assert captured["start"]["model"] == "chosen-model"
    assert captured["start"]["node"] == "targon"


def test_an_unknown_node_is_refused_before_any_delivery_starts(monkeypatch, tmp_path) -> None:
    """An unknown ``--node`` is a concrete refusal, never a silent local run."""
    captured = _stub_delivery(monkeypatch, tmp_path)
    args = argparse.Namespace(
        workspace=str(tmp_path), repo="owner/repo", node="nope", model="m", command="deliver"
    )
    code = cli._run_delivery(args, external_id="GH-208")  # noqa: SLF001 - entry test
    assert code == 1
    assert "start" not in captured  # no delivery session was started


def test_a_malformed_model_is_refused_before_any_delivery_starts(monkeypatch, tmp_path) -> None:
    """A malformed ``--model`` is a concrete refusal, never a silent default."""
    captured = _stub_delivery(monkeypatch, tmp_path)
    args = argparse.Namespace(
        workspace=str(tmp_path), repo="owner/repo", node="local", model="two words", command="deliver"
    )
    code = cli._run_delivery(args, external_id="GH-208")  # noqa: SLF001 - entry test
    assert code == 1
    assert "start" not in captured  # no delivery session was started
