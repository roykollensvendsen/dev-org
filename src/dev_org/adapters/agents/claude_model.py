"""The model a Claude Code session ran on, read from the session's own output (issue #1445).

Claude Code chooses its model itself, so dev-org's configuration often names
none and the PR body said "Made by: claude-code, unknown". Each result the
session returns carries ``model_usage``: the models it called, with what each
cost. The model that did the work is the one that cost the most; a helper
model (a small one for titles or summaries) costs less.

Before the session runs, the model it starts with is the one the delivery asks
for, else the one Claude Code's own settings name, so the session start can
record it (issue #6905).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path


def _settings_files(workspace: Path, home: Path) -> tuple[Path, ...]:
    """Claude Code's settings files in the order it reads them, the last one winning."""
    return (
        home / ".claude" / "settings.json",
        workspace / ".claude" / "settings.json",
        workspace / ".claude" / "settings.local.json",
    )


def _named_model(path: Path) -> str | None:
    """The model one settings file names, or None when it names none or cannot be read."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    model = data.get("model") if isinstance(data, dict) else None
    return model.strip() if isinstance(model, str) and model.strip() else None


def settings_model(workspace: Path, home: Path | None = None) -> str | None:
    """The model Claude Code's user, project and local settings name for ``workspace``, or None."""
    found = None
    for path in _settings_files(workspace, home or Path.home()):
        found = _named_model(path) or found
    return found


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
