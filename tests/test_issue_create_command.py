"""An agent opens a new issue through dev-org, never GitHub's own tool (issue #5180).

``dev-org issue create`` runs against the file-based board the wiring picks
for a ``local:`` repository, so nothing on GitHub is touched.
"""

from __future__ import annotations

import pathlib
import shutil
from typing import TYPE_CHECKING

from dev_org import cli

if TYPE_CHECKING:
    import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOOD_BODY = (ROOT / "example" / "issue-body.md").read_text(encoding="utf-8")


def _run(tmp_path: pathlib.Path, title: str, body: str) -> int:
    shutil.copytree(ROOT / "example" / "show-board", tmp_path / "board", dirs_exist_ok=True)
    body_file = tmp_path / "body.md"
    body_file.write_text(body, encoding="utf-8")
    repo = f"local:{tmp_path}/board"
    return cli.main(["issue", "create", "--title", title, "--body-file", str(body_file), "--repo", repo])


def _files(tmp_path: pathlib.Path) -> set[str]:
    return {path.name for path in (tmp_path / "board").iterdir()}


def test_create_opens_one_issue_on_the_local_board_and_shows_it(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {path.name for path in (ROOT / "example" / "show-board").iterdir()}

    assert _run(tmp_path, "Open an issue through dev-org", GOOD_BODY) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("opened #")
    assert out[1].endswith("Open an issue through dev-org")
    assert len(_files(tmp_path) - before) == 1


def test_a_broken_body_or_long_title_opens_nothing_and_lists_every_fault(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {path.name for path in (ROOT / "example" / "show-board").iterdir()}

    assert _run(tmp_path, "x" * 61, "Just a few words.\n") == 1

    out = capsys.readouterr().out
    assert "over the limit of 60" in out
    assert len(out.splitlines()) > 2
    assert _files(tmp_path) == before


def test_the_command_reaches_the_board_through_the_wiring_and_core_door() -> None:
    text = (ROOT / "src" / "dev_org" / "entries" / "commands" / "issue_edit.py").read_text(encoding="utf-8")

    assert "board_wiring.show_board" in text
    assert "board_front.create_issue" in text
    assert "dev_org.adapters.gateway" not in text
