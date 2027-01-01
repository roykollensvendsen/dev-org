"""The view tests keep GitHub's answers in a folder of each test's own (issue #4838).

On a machine where ``gh`` is logged in, the views ask GitHub and keep its
answers in ``forms.stats_cache_dir()``, which lies in the state folder the run
was given. Each test gets a cache folder under its own ``tmp_path`` instead,
so no view test writes into dev-org's real records.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def own_stats_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the stats cache at a folder only this test uses."""
    own = tmp_path / "stats-cache"
    monkeypatch.setattr(forms, "stats_cache_dir", lambda: own)
    return own
