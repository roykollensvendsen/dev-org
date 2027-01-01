"""The views' tmux tests lie in the views folder, not the shared one (issue #6090)."""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = HERE.parents[4]
MOVED = ("test_tmux_views.py",)


def test_no_moved_views_test_is_back_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    back = sorted(paths & {f"tests/{name}" for name in MOVED})
    assert back == [], f"move these back into {HERE.relative_to(ROOT)}: {back}"
    assert all((HERE / name).is_file() for name in MOVED)
