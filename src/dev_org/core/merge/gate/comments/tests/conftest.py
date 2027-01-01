"""Each comments test keeps its records in folders of its own (issue #6065).

The shared ``tests/`` folder gives every test its own dev-org folders, but its
fixtures do not reach this folder. Without this, a test here that wrote to the
state or config folder would write into the live loop's folders.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def own_dev_org_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the state and config folders at folders only this test uses."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
