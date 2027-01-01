"""The quality code lives in its own folder, and nothing reaches for its old paths (issue #2020)."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
#: The one quality file kept beside the quality folder on purpose: the commands' door (issue #3916).
DOOR = "quality_door"
#: The core folder that holds the quality folder and its door (ADR-DEV-047).
DOOR_FOLDER = SRC / "core" / "observe" / "quality"
OLD_PATH = re.compile(r"dev_org\.core\.quality_(?!door\b)\w+|from dev_org\.core import quality\b")


def test_no_quality_file_is_left_at_the_top_of_the_core() -> None:
    assert sorted(path.name for path in DOOR_FOLDER.glob("quality*.py")) == [f"{DOOR}.py"]


def test_no_module_imports_a_quality_file_from_its_old_place() -> None:
    stale = [str(path.relative_to(SRC)) for path in SRC.rglob("*.py") if OLD_PATH.search(path.read_text())]
    assert stale == []


def test_no_test_imports_a_quality_file_from_its_old_place() -> None:
    here = Path(__file__).resolve()
    stale = [path.name for path in here.parent.rglob("test_*.py") if OLD_PATH.search(path.read_text())]
    assert stale in ([], [here.name])


def test_every_caller_of_the_quality_folder_imports() -> None:
    callers = [
        "dev_org.entries.commands.quality",
        "dev_org.entries.commands.work",
        "dev_org.entries.cli.quality_refresh",
        "dev_org.service.journal.quality_backfill",
        "dev_org.entries.tui.quality.screen",
        "dev_org.entries.tui.quality.hotspots",
    ]
    for name in callers:
        importlib.import_module(name)
