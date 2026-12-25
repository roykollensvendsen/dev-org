"""The pictures on a pull request show every Quality view, beside the approved demo's (issue #3395).

On 23.12 PR #3345 added the Complexity view, and its pictures said no screen
changed: they covered only each tab's first view.
"""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

from dev_org.tui import shots, shots_demo, shots_views
from dev_org.tui.quality import complexity as quality_complexity
from dev_org.tui.quality.screen import QualityTab

if TYPE_CHECKING:
    import pytest


_DRAW_VIEWS = shots_views.take_pictures


@functools.cache
def _views() -> dict[str, str]:
    """The views drawn once for the tests: each drawing costs seconds."""
    return _DRAW_VIEWS()


async def _none(*_args: Any) -> dict[str, str]:
    return {}


def test_the_pr_pictures_hold_every_quality_view_and_the_demos_views(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shots, "_take", _none)
    monkeypatch.setattr(shots, "take_tabs", lambda _world=None: {})
    monkeypatch.setattr(shots_views, "take_pictures", _views)
    names = set(shots.take())
    views = {shots_views.picture(view) for view in QualityTab.BUILT}
    assert views <= names
    assert {"quality-complexity", "quality-sub-levels", "quality-coupling-trend"} <= views
    demos = {name for name in names if name.startswith(shots_demo.PREFIX)}
    assert {shots_demo.name("Complexity"), shots_demo.name("Summary")} <= demos
    assert {name.removeprefix(shots_demo.PREFIX) for name in demos} <= views


def test_a_change_to_one_views_code_changes_that_views_picture_only(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _views()
    monkeypatch.setattr(quality_complexity, "place", lambda _func: "changed/by/the/pull/request.py")
    after = shots_views.take_pictures()
    changed = [name for name in after if before.get(name) != after[name]]
    assert changed == [shots_views.picture(quality_complexity.VIEW)]
    assert "changed/by/the/pull/request.py" in shots.screen_text(after["quality-complexity"])


def test_a_checkout_without_the_demo_draws_no_demo_pictures(tmp_path: Any) -> None:
    assert shots_demo.take(tmp_path / "missing.py") == {}
