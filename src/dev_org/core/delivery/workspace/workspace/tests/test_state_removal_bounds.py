"""A removal never deletes a file dev-org did not make (DEL-R38, epic #653).

DEL-R38 says that under a test dev-org's folders are temporary ones, and that
clean-up refuses anything outside them. Moving worktrees outside dev-org's own
folders is already refused; removing kept files is not. One check in the state
module now says whether a path lies inside dev-org's two folders after resolving
symbolic links, and the housekeeping that removes stop markers, leases and stale
state files passes every removal through it. A refused path is left in place
with one error line that names it. These tests prove the check and the removal
for files inside and outside the folders, and for a link that points outside.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.workspace.workspace import housekeeping
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib


@pytest.fixture(autouse=True)
def folders(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every test its own dev-org state and config folders."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def test_the_check_accepts_a_path_inside_the_folders() -> None:
    """A file in the state folder and one in the config folder are both in bounds."""
    state_file = forms.state_dir() / "loop-stop"
    config_file = forms.config_dir() / "store-dsn"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.parent.mkdir(parents=True, exist_ok=True)
    assert forms.is_inside_dev_org_folders(state_file) is True
    assert forms.is_inside_dev_org_folders(config_file) is True


def test_the_check_refuses_a_path_outside_the_folders(tmp_path: pathlib.Path) -> None:
    """A file in a sibling temporary folder is outside dev-org's two folders."""
    outside = tmp_path / "elsewhere" / "precious.txt"
    outside.parent.mkdir(parents=True)
    assert forms.is_inside_dev_org_folders(outside) is False


def test_the_check_refuses_a_link_that_points_outside(tmp_path: pathlib.Path) -> None:
    """A link inside the folders that points outside is resolved and refused."""
    outside = tmp_path / "outside" / "precious.txt"
    outside.parent.mkdir(parents=True)
    outside.write_text("precious", encoding="utf-8")
    link = forms.state_dir() / "link.txt"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)
    assert forms.is_inside_dev_org_folders(link) is False


def test_a_stale_file_inside_the_state_folder_is_removed() -> None:
    """A stale file the loop left in the state folder is still removed."""
    stale = forms.state_dir() / "loop-stop"
    stale.parent.mkdir(parents=True)
    stale.write_text("stopped", encoding="utf-8")

    assert housekeeping.remove_file(stale) is True
    assert not stale.exists()
    assert forms.state_dir().exists()


def test_a_file_in_a_sibling_temporary_folder_is_refused_and_named(
    tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A file outside the two folders is left in place, and one error line names it."""
    sibling = tmp_path / "elsewhere" / "precious.txt"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("precious", encoding="utf-8")
    state_dir = forms.state_dir()
    state_dir.mkdir(parents=True)

    with caplog.at_level(logging.ERROR, logger="dev_org.core.workspace.housekeeping"):
        assert housekeeping.remove_file(sibling) is False

    assert sibling.is_file()
    assert sibling.read_text(encoding="utf-8") == "precious"
    assert state_dir.exists()
    assert caplog.text.count(str(sibling)) == 1
