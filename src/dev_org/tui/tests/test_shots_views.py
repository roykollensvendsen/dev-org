"""A pull request's pictures cover each sub-view of a tab, and name the code that draws it (issue #3395).

On 23 Dec PR #3345 added a Quality sub-view; its pictures showed only the
tab's first view and said no screen changed, though the new view differed
from the approved demo in six ways.
"""

from __future__ import annotations

import asyncio
import functools
import json
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.tui import shots, shots_demo, shots_views
from dev_org.tui.quality import hotspots as quality_hotspots

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[4]


@functools.cache
def _pictures() -> dict[str, str]:
    """The tab pictures, drawn once: each drawing costs seconds of processor time."""
    return shots.take_tabs()


def test_each_quality_sub_view_gets_a_picture_of_its_own() -> None:
    pictures = _pictures()
    for name in shots_views.names("quality"):
        assert name in pictures
    assert "tab-quality-hotspots" in pictures
    assert "Hotspots" in shots.screen_text(pictures["tab-quality-hotspots"])
    assert len(set(map(pictures.get, shots_views.names("quality")))) == len(shots_views.names("quality"))


def test_a_change_to_one_sub_views_code_changes_that_sub_views_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _pictures()
    monkeypatch.setattr(quality_hotspots, "TITLE", "Busy code with bad findings")
    after = shots.take_tabs()
    assert before["tab-quality-hotspots"] != after["tab-quality-hotspots"]
    assert "Busy code with bad findings" in shots.screen_text(after["tab-quality-hotspots"])
    assert before["tab-quality"] == after["tab-quality"]
    assert before["tab-quality-modules"] == after["tab-quality-modules"]


def test_the_manifest_names_each_sub_views_own_file_and_its_demo() -> None:
    manifest = shots_views.manifest()
    hotspots = manifest["tab-quality-hotspots"]
    assert hotspots["files"] == ["src/dev_org/tui/quality/hotspots.py"]
    assert hotspots["demo"] == shots_views.QUALITY_DEMO
    for entry in manifest.values():
        for file in entry["files"]:
            assert (ROOT / file).is_file()
    assert (ROOT / shots_views.QUALITY_DEMO).is_file()


def test_the_written_pictures_carry_the_manifest_beside_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pictures = {"tab-quality": "<svg/>", "tab-quality-hotspots": "<svg/>"}
    monkeypatch.setattr(shots, "take", lambda _world=None: pictures)
    written = shots.write(tmp_path)
    assert {p.name for p in written} == {"tab-quality.svg", "tab-quality-hotspots.svg"}
    manifest = json.loads((tmp_path / shots_views.MANIFEST).read_text(encoding="utf-8"))
    assert manifest == shots_views.manifest()


def test_the_approved_demo_draws_its_sub_views_under_the_real_pictures_names() -> None:
    demo = asyncio.run(shots_demo.take(shots.SIZE))
    assert "tab-quality" in demo
    assert "tab-quality-hotspots" in demo
    assert set(demo) & set(shots_views.names("quality")) >= {"tab-quality-modules", "tab-quality-coverage"}
    assert "Hotspots" in shots.screen_text(demo["tab-quality-hotspots"])
    assert demo["tab-quality"] != demo["tab-quality-hotspots"]
