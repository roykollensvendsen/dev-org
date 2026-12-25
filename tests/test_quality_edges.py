"""The import edges whose removal alone lowers the propagation cost most (issue #4205)."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from dev_org.commands import quality
from dev_org.core.adapter_contracts.language import FileFacts
from dev_org.core.quality import edges, propagation

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: A chain a -> b -> ... -> g, and one shortcut from a straight to g.
_IMPORTS = {
    "a": ("b.start", "g.end"),
    "b": ("c.helper",),
    "c": ("d.helper", "d.other"),
    "d": ("e",),
    "e": ("f.helper",),
    "f": ("g.end",),
    "g": (),
}


def _read() -> dict[str, list[FileFacts]]:
    return {
        mod: [FileFacts(path=f"{mod}.py", lines=1, functions=(), classes=(), imports=names)]
        for mod, names in _IMPORTS.items()
    }


def _brute_gain(pairs: set[tuple[str, str]], cut: tuple[str, str]) -> float:
    """The gain worked out the slow way: the whole cost before, less the whole cost after."""
    modules = list(_IMPORTS)

    def cost(kept: set[tuple[str, str]]) -> float:
        adjacency: dict[str, set[str]] = {}
        for a, b in kept:
            adjacency.setdefault(a, set()).add(b)
        reaches = propagation.reach(adjacency, modules)
        return 100 * sum(r + 1 for r in reaches.values()) / len(modules) ** 2

    return round(cost(pairs) - cost(pairs - {cut}), 2)


def test_seven_module_graph_ranks_the_edges_by_what_their_removal_saves() -> None:
    found = edges.crossings(_read())
    rows = edges.ranked(found, _IMPORTS, 7)
    order = [(r["from"], r["to"]) for r in rows]
    assert order == [
        ("c", "d"),
        ("d", "e"),
        ("b", "c"),
        ("e", "f"),
        ("a", "b"),
        ("f", "g"),
        ("a", "g"),
    ]
    assert [r["gain"] for r in rows] == [_brute_gain(set(found), edge) for edge in order]
    assert rows[0]["gain"] == 22.45
    assert rows[-1]["gain"] == 0


def test_each_edge_names_what_crosses_it_and_the_files_that_import_it() -> None:
    rows = edges.ranked(edges.crossings(_read()), _IMPORTS, 2)
    assert len(rows) == 2
    assert rows[0]["names"] == ["helper", "other"]
    assert rows[0]["files"] == ["c.py"]
    assert rows[0]["to_files"] == ["d.py"]
    assert edges.edge_line(rows[0]) == "22.45  c -> d  helper, other"


def test_a_whole_module_import_is_named_by_the_module() -> None:
    found = edges.crossings(_read())
    assert found[("d", "e")].names == {"e"}


def _write_tree(root: Path) -> None:
    source = root / "src" / "dev_org"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("", encoding="utf-8")
    for mod, names in _IMPORTS.items():
        lines = [f"import dev_org.{n}" if "." not in n else _from_line(n) for n in names]
        (source / f"{mod}.py").write_text("\n".join([*lines, "X = 1", ""]), encoding="utf-8")


def _from_line(name: str) -> str:
    module, _, item = name.rpartition(".")
    return f"from dev_org.{module} import {item}"


def test_the_quality_command_prints_the_costliest_edges_of_a_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert quality.quality_command(argparse.Namespace(edges="3")) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[1:4] for line in lines] == [["c", "->", "d"], ["d", "->", "e"], ["b", "->", "c"]]
    assert lines[0].endswith("helper, other")


def test_a_name_inside_a_folder_module_is_named_inside_the_file_that_holds_it() -> None:
    paths = ["core/quality/__init__.py", "core/quality/propagation.py"]
    assert edges.holder("core.quality.propagation.cost", paths) == "core/quality/propagation.py"
    assert edges.holder("core.quality.CLEAN", paths) == "core/quality/__init__.py"
    assert edges.holder("core.other.x", paths) is None


def test_a_cycle_is_ranked_too() -> None:
    read = {
        "a": [FileFacts(path="a.py", lines=1, functions=(), classes=(), imports=("b.x",))],
        "b": [FileFacts(path="b.py", lines=1, functions=(), classes=(), imports=("a.y", "c.z"))],
        "c": [FileFacts(path="c.py", lines=1, functions=(), classes=(), imports=())],
    }
    found = edges.crossings(read)
    rows = {(r["from"], r["to"]): r["gain"] for r in edges.ranked(found, read, 3)}
    # Without b -> c, a and b still reach each other: each loses c alone.
    assert rows[("b", "c")] == round(100 * 2 / 9, 2)
    # Without a -> b, a reaches nothing: it loses b and c.
    assert rows[("a", "b")] == round(100 * 2 / 9, 2)
    # Without b -> a, b still reaches c: it loses a alone.
    assert rows[("b", "a")] == round(100 * 1 / 9, 2)
