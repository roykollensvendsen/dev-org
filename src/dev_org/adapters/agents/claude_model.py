"""The model a Claude Code session ran on, read from the session's own output (issue #1445).

Claude Code chooses its model itself, so dev-org's configuration often names
none and the PR body said "Made by: claude-code, unknown". Each result the
session returns carries ``model_usage``: the models it called, with what each
cost. The model that did the work is the one that cost the most; a helper
model (a small one for titles or summaries) costs less.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def reported_model(transcript: Iterable[object]) -> str | None:
    """The model that cost the most across ``transcript``'s results, or None when none is named."""
    costs: dict[str, float] = {}
    for message in transcript:
        usage = getattr(message, "model_usage", None)
        if not isinstance(usage, Mapping):
            continue
        for name, figures in usage.items():
            if not isinstance(name, str) or not name.strip():
                continue
            cost = figures.get("costUSD") if isinstance(figures, Mapping) else None
            costs[name] = costs.get(name, 0.0) + (float(cost) if isinstance(cost, int | float) else 0.0)
    if not costs:
        return None
    return max(costs, key=lambda name: costs[name])
