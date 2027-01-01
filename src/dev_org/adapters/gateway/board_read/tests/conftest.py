"""Each board-read test keeps its records in folders of its own (issue #6012).

The shared ``tests/`` folder gives every test its own dev-org folders, but its
fixtures do not reach this folder. A board read keeps its last good read and
the issues it saw close in the state folder, so without this a test here would
read and overwrite the live loop's kept copy.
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
