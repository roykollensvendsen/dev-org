"""The loop's one look creates each missing BOARD-R9 label with its text (issue #6501).

A gateway test double stands in for GitHub: it lists the labels it holds and
records every label it is asked to create, so no test here reaches GitHub.
"""

from __future__ import annotations

import argparse
from typing import Any

from dev_org.model.names import labels
from dev_org.service.loop.loop_control import start as loop_start


class LabelGateway:
    """A repository's labels as the gateway offers them, held in memory."""

    def __init__(self, held: dict[str, str]) -> None:
        self.held = dict(held)
        self.created: list[tuple[str, str]] = []

    def label_names(self) -> list[str]:
        """Every label name the repository has."""
        return list(self.held)

    def create_label(self, name: str, description: str) -> None:
        """Create one label with its description."""
        self.created.append((name, description))
        self.held[name] = description


class _Loop:
    """A board loop that chooses nothing."""

    def __init__(self, **_parts: object) -> None:
        self.stuck_prs: object = None

    def run_once(self) -> None:
        return None


def _look(gateway: LabelGateway) -> int:
    """One default look whose label step runs against ``gateway``."""

    def ensure(_repo: str) -> tuple[str, ...]:
        return labels.ensure(gateway.label_names(), gateway.create_label)

    parts: Any = loop_start.AttemptParts(
        load=lambda _folder: {},
        look=lambda *_args: 1,
        engine_processes=list,
        measure_delivery=lambda _repo: None,
        make_loop=_Loop,
        stuck_prs=lambda _repo: list,
        fetch=lambda _repo: [],
        ensure_labels=ensure,
    )
    look = vars(loop_start)["_start_once_default"]
    args = argparse.Namespace(repo="owner/repo", max_concurrent=1)
    return int(look(args, lambda: None, lambda *_a, **_k: 0, parts))


def test_a_look_creates_each_missing_label_with_the_tables_description() -> None:
    """AC1: every table label the repository lacks is created with the table's text."""
    gateway = LabelGateway({})

    assert _look(gateway) == 0

    assert gateway.created == [(spec.name, spec.description) for spec in labels.LABELS]


def test_a_look_leaves_an_existing_label_alone_and_makes_no_area_label() -> None:
    """AC2: an existing label keeps its own text, and no area: label is created."""
    held = {"ready": "the owner's own words", "area:board": "the writer's family"}
    gateway = LabelGateway(held)

    assert _look(gateway) == 0

    created = [name for name, _text in gateway.created]
    assert "ready" not in created
    assert gateway.held["ready"] == "the owner's own words"
    assert not any(name.startswith(labels.AREA_PREFIX) for name in created)
    assert created == [spec.name for spec in labels.LABELS if spec.name != "ready"]
