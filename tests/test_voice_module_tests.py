"""A pull request inside the voice module runs the voice tests alone (issue #3053).

The module's declaration names its tests, and ``scripts/ci_changes.py`` picks
them for a change there. No other declared module uses the voice module.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
DECLARATION = ROOT / "src" / "dev_org" / "voice" / "module.toml"


def _named() -> list[str]:
    """The tests the voice module's declaration names."""
    tests: list[str] = tomllib.loads(DECLARATION.read_text(encoding="utf-8"))["module"]["tests"]
    return tests


def test_a_voice_change_runs_only_the_voice_tests() -> None:
    """The script CI runs, given a change of the plug-in alone."""
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "ci_changes.py"), "pull_request"],
        input="src/dev_org/voice/plugin.py\n",
        capture_output=True,
        text=True,
        check=True,
    )
    named = _named()
    assert "tests/test_voice_plugin_start.py" in named
    assert done.stdout.splitlines() == [
        "code=false",
        "docs=false",
        "folders=src/dev_org/voice",
        f"tests={' '.join(sorted(named))}",
    ]
