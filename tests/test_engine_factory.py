"""The one factory that picks where a delivery's engine runs (issue #347)."""

from __future__ import annotations

from typing import Any

from dev_org.providers.engine_factory import choose_engine

LOCAL: Any = object()
REMOTE: Any = object()


def _choose(node_id: str, *, remote_on: bool = True, built: Any = REMOTE) -> Any:
    return choose_engine(
        local=LOCAL,
        node_id=node_id,
        remote_on=remote_on,
        switch="SWITCH",
        build_remote=lambda _engine, _node: built,
    )


def test_the_local_node_keeps_the_local_engine() -> None:
    assert _choose("local").engine is LOCAL
    assert _choose("").engine is LOCAL


def test_a_switched_on_node_gets_the_engine_built_for_it() -> None:
    assert _choose("targon").engine is REMOTE


def test_a_switched_off_node_is_refused_by_name_and_never_run_locally() -> None:
    choice = _choose("targon", remote_on=False)
    assert choice.engine is None
    assert "targon is switched off" in choice.refusal
    assert "SWITCH=on" in choice.refusal


def test_a_node_without_an_engine_is_a_blockage_not_a_local_run() -> None:
    choice = _choose("hippius", built=None)
    assert choice.engine is None
    assert "not available" in choice.refusal
