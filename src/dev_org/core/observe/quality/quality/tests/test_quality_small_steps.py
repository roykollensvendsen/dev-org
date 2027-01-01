"""Reading the quality settings and grouping a module's files keep their answers (issue #2822)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality.jobs import import_groups
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile, from_table
from dev_org.model.contracts.adapter_contracts.language import FileFacts

#: The measured package, as ``dev-org quality`` measures it.
PACKAGE = Path(__file__).resolve().parents[7] / "src" / "dev_org"

BASE = Profile(
    name="base",
    members={"old": "low"},
    ranks={"low": 0},
    limits={"big_file": 800, "complex": 10},
    cuts={"size": (0.0, 10.0), "coverage": (90.0, 80.0)},
)


def _file(path: str, *imports: str) -> FileFacts:
    return FileFacts(path=path, lines=1, functions=None, classes=None, imports=imports)


def test_a_table_that_sets_every_key() -> None:
    """Each value replaces the base's, in the profile's own types; limits and cuts change by entry."""
    table = {
        "name": "shop",
        "version": 3,
        "default_layer": "other",
        "split": ["web"],
        "overall": ["size", "coverage"],
        "cleanup_limit": "5",
        "layers": {"store": "0", "web": 1},
        "members": {"db": "store", "pages": "web"},
        "paths": {"web": ["store"]},
        "limits": {"complex": "12"},
        "cuts": {"size": [1, 2, 3, 4]},
    }
    assert from_table(table, BASE) == Profile(
        name="shop",
        version=3,
        default_layer="other",
        split=("web",),
        groups={},  # a project's own split folders drop dev-org's grouping folders
        overall=("size", "coverage"),
        cleanup_limit=5,
        ranks={"store": 0, "web": 1},
        members={"db": "store", "pages": "web"},
        paths={"web": ("store",)},
        limits={"big_file": 800, "complex": 12},
        cuts={"size": (1.0, 2.0, 3.0, 4.0), "coverage": (90.0, 80.0)},
    )


@pytest.mark.parametrize("base", [CLEAN, BASE])
def test_a_table_that_sets_no_key(base: Profile) -> None:
    """An empty table leaves the base as it was."""
    assert from_table({}, base) == base


def test_layers_alone_forget_the_base_s_members() -> None:
    """New layers drop the old module map; a new module map alone keeps the old layers."""
    layered = from_table({"layers": {"web": 1}}, BASE)
    assert (layered.ranks, layered.members) == ({"web": 1}, {})
    placed = from_table({"members": {"db": "low"}}, BASE)
    assert (placed.ranks, placed.members) == ({"low": 0}, {"db": "low"})


def test_the_longest_matching_name_wins() -> None:
    """An import that matches a file and a longer-named one joins the longer-named one only."""
    facts = [
        _file("shop/web.py"),
        _file("shop/web/pages.py"),
        _file("shop/user.py", "shop.web.pages.Page"),
    ]
    expected = [["shop/user.py", "shop/web/pages.py"], ["shop/web.py"]]
    assert import_groups(facts) == expected
    assert import_groups(facts[::-1]) == expected


def test_imports_that_join_nothing() -> None:
    """A file's import of itself, of a stranger or of a name that only starts alike joins no files."""
    facts = [
        _file("shop/__init__.py", "shop.web", "shop.user"),
        _file("shop/web.py", "shop.web.Page", "other.thing"),
        _file("shop/user.py", "shop.website"),
        FileFacts(path="shop/raw.py", lines=1, functions=None, classes=None, imports=None),
    ]
    assert import_groups(facts) == [["shop/raw.py"], ["shop/user.py"], ["shop/web.py"]]


def test_no_function_of_the_quality_module_is_too_complex() -> None:
    """The module that grades the code keeps its own limit, measured as ``dev-org quality`` does."""
    doc = quality.measure(PACKAGE, adapter=PythonAdapter())
    (row,) = [m for m in doc["modules"] if m["module"] == "core.observe.quality.quality"]
    assert row["functions"] > 0
    assert row["complex"]["over_10"] == []
