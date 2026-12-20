"""The tmux folder keeps the shape issue #2142 gave it.

Tmux session control lives in its own folder, split into small files, with
a declaration of what it may use and an agent file that opens on the rule
never to kill a tmux server, client or session by pattern (issue #330).
"""

from __future__ import annotations

import pathlib
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
FOLDER = ROOT / "src" / "dev_org" / "core" / "tmux"


def test_the_old_single_file_is_gone_and_no_part_passes_400_lines() -> None:
    assert not (ROOT / "src" / "dev_org" / "core" / "tmux_sessions.py").exists()
    long_parts = [p.name for p in FOLDER.glob("*.py") if len(p.read_text().splitlines()) > 400]
    assert long_parts == []


def test_the_folder_declares_its_uses_and_its_expert() -> None:
    declared = tomllib.loads((FOLDER / "module.toml").read_text())
    assert declared["module"]["name"] == "dev_org.core.tmux"
    assert isinstance(declared["module"]["uses"], list)
    assert declared["maintainers"]["module_expert"] == "AGENTS.md"


def test_the_expert_file_states_the_never_kill_by_pattern_rule() -> None:
    text = (FOLDER / "AGENTS.md").read_text()
    assert "Never kill a tmux server, client or session by pattern" in text
    assert "TMUX_TMPDIR" in text
