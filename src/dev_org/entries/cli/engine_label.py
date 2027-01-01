"""Whether an issue's ``engine:<name>`` label can be followed, by the project's settings (issue #4473).

The label sends an issue to the engine it names. The core words the faults
(``labels.engine_label_fault``); this module knows which engines have lanes:
the ones ``[lanes]`` counts on the hub, and the ones it asks for on a rented
place. When the hub counts no engine, its lanes run the configured engine, or
the one with a daily limit on attempts. The loop and ``dev-org show`` ask the
same rule, so both give the same reason.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from dev_org.model.names import labels
from dev_org.service import settings
from dev_org.service.delivery import engine_facts

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.model.board.board import BoardIssue

    type Hold = Callable[[BoardIssue], str | None]
    type Select = Callable[..., BoardIssue | None]

#: The engine an issue may always be sent to on a hub that counts no lanes (issue #941).
CLAUDE_CODE = "claude-code"
#: Codex runs on the operator's own ChatGPT login, on the hub, under its own cap (issue #5077).
CODEX = "codex"


def rented_engines(lanes: Mapping[str, object]) -> frozenset[str]:
    """The engines the ``[lanes.<place>]`` tables give lanes: none on the owner's login, which stays home."""
    asked = {engine for engines in engine_facts.place_lane_counts(lanes).values() for engine in engines}
    specs = {engine: engine_facts.lookup(engine) for engine in asked}
    return frozenset(engine for engine, spec in specs.items() if spec is not None and not spec.own_login)


def engines_with_lanes(lanes: Mapping[str, object], configured: str) -> frozenset[str]:
    """Every engine the ``[lanes]`` table gives a lane, on the hub or on a rented place."""
    hub = engine_facts.lane_counts(lanes) or (configured, CLAUDE_CODE, CODEX)
    return rented_engines(lanes) | frozenset(hub)


def hold_rule(args: argparse.Namespace | None = None) -> Hold:
    """The rule that says why an issue's engine label cannot be followed, or None when it can."""
    configured = engine_facts.configured_engine(args or argparse.Namespace(), settings.project_settings())
    engines = engines_with_lanes(settings.settings_table("lanes"), configured)
    return lambda issue: labels.engine_label_fault(issue.labels, engines)


def pinned_engine(issue: BoardIssue) -> str | None:
    """The engine the issue's one ``engine:`` label names, else None: any engine may take it."""
    named = labels.engine_names(issue.labels)
    return named[0] if len(named) == 1 else None


def selecting(hold: Hold, select: Select) -> Select:
    """The loop's selection with every issue whose engine label cannot be followed left out and named.

    It covers a hub that counts no lanes per engine, where the loop has no
    engine lanes to ask.
    """

    def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
        on_skip = kwargs.get("on_skip")
        kept = []
        for issue in issues:
            reason = hold(issue)
            if reason is None:
                kept.append(issue)
            elif callable(on_skip):
                on_skip(issue, reason)
        return select(kept, **kwargs)

    return _select


__all__ = ["engines_with_lanes", "hold_rule", "pinned_engine", "rented_engines", "selecting"]
