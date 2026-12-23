"""Which sub-views a pull request touches, and their approved demo's pictures (issue #3395).

The view writes ``views.json`` beside its pictures: for each sub-view, the
files that draw it alone and the approved demo it was built to. This module
reads that file only; it knows no sub-view by name. A checkout from before
the file existed has none, and then no sub-view counts as touched.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

#: The file the view writes beside its pictures.
MANIFEST = "views.json"


@dataclass(frozen=True)
class SubView:
    """One sub-view: the files that draw it alone, and its approved demo when it has one."""

    files: tuple[str, ...] = ()
    demo: str = ""


def read(folder: Path) -> dict[str, SubView]:
    """The sub-views the pictures in ``folder`` were drawn with, by picture name; empty without the file."""
    path = folder / MANIFEST
    if not path.exists():
        return {}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return {
        str(name): SubView(tuple(entry.get("files", ())), str(entry.get("demo", "")))
        for name, entry in loaded.items()
    }


def touched(views: Mapping[str, SubView], files: Sequence[str]) -> frozenset[str]:
    """The sub-views whose own drawing code is among the changed ``files``."""
    return frozenset(name for name, view in views.items() if set(view.files) & set(files))


def demo_pictures(
    views: Mapping[str, SubView], shown: Sequence[str], draw: Callable[[], Mapping[str, bytes]]
) -> dict[str, bytes]:
    """The approved demo's picture of each ``shown`` sub-view it has.

    ``draw`` draws the demo; it is only called when a shown sub-view has one.
    """
    wanted = [name for name in shown if name in views and views[name].demo]
    if not wanted:
        return {}
    drawn = draw()
    return {name: drawn[name] for name in wanted if name in drawn}
