"""The quality measures live in one folder of the core (issue #2020, ADR-DEV-036)."""

from __future__ import annotations

import importlib
from pathlib import Path

CORE = Path(__file__).parent.parent / "src" / "dev_org" / "core"
PARTS = ("measure", "groom", "history", "jobs", "profile")


def test_the_quality_folder_holds_every_part_and_no_loose_file_is_left() -> None:
    loose = sorted(p.name for p in CORE.glob("quality*.py"))
    assert loose == []
    for part in PARTS:
        module = importlib.import_module(f"dev_org.core.quality.{part}")
        assert Path(str(module.__file__)).parent == CORE / "quality"
