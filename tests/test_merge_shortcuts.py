"""The merge commands hold no shortcut into an adapter, six fewer than before (issue #3607)."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from tests import test_architecture as rules

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure

if TYPE_CHECKING:
    from pathlib import Path

#: The imports the merge step held before its door, appended to a copy to count them again.
OLD_MERGE_STEP_IMPORTS = """
from dev_org.gateway.github_ci_handback import (
    main_logs_on,
    red_partials_released_on,
    red_prs_on,
    red_run_source,
    rerun_on,
)
from dev_org.gateway.service import GatewayService
"""


def _shortcuts(src: Path) -> tuple[int, list[str]]:
    """The system's shortcut count, and the names the merge commands reach by one."""
    doc = measure.measure(src, adapter=PythonAdapter())
    merge = [m for m in doc["modules"] if m["module"] in {"commands.merge", "commands.merge_step_wiring"}]
    assert merge
    return doc["system"]["shortcuts"], [line["name"] for m in merge for line in m["shortcut_lines"]]


def test_the_merge_commands_hold_no_shortcut_and_their_old_imports_would_add_six(tmp_path: Path) -> None:
    """Issue #3607 AC2: no merge shortcut is left, and the count is six below its old one."""
    count, names = _shortcuts(rules.SRC)
    assert names == []
    before = tmp_path / "dev_org"
    shutil.copytree(rules.SRC, before, ignore=shutil.ignore_patterns("__pycache__"))
    with (before / "commands" / "merge_step_wiring.py").open("a", encoding="utf-8") as command:
        command.write(OLD_MERGE_STEP_IMPORTS)
    old_count, old_names = _shortcuts(before)
    assert len(old_names) == 6
    assert old_count - count == 6
