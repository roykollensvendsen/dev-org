"""The suite cannot reach the operator's tmux server (issue #4769).

The refusal of a tmux call without ``-S`` is proven in
``test_tmux_socket_guard.py`` (issue #5764).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def test_the_suite_points_tmux_at_a_throwaway_folder() -> None:
    folder = Path(os.environ["TMUX_TMPDIR"]).resolve()
    assert folder.is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert folder.name.startswith("devorg-test-tmux-")
    assert "TMUX" not in os.environ
