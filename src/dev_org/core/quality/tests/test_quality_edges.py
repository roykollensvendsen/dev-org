"""Issue #4205: the import edges whose removal alone lowers propagation cost most."""

from __future__ import annotations

import argparse
import itertools
from typing import TYPE_CHECKING

import pytest

from dev_org.cli_errors import CliError, Exit
from dev_org.commands import quality as quality_command
from dev_org.core import quality_door
from dev_org.core.adapter_contracts.language import FileFacts
from dev_org.core.quality import edges, propagation

if TYPE_CHECKING:
    from pathlib import Path

#: Seven modules: ``app`` reaches the heavy ``engine`` subsystem through one name of ``tools``.
IMPORTS = {
    "app": ("tools.slug", "util.clock"),
    "tools": ("engine.run", "util.clock"),
    "engine": ("store.save", "net.fetch", "log.say"),
    "store": ("log.say",),
    "net": ("log.say",),
    "util": (),
    "log": (),
}


def read(imports: dict[str, tuple[str, ...]] = IMPORTS) -> dict[str, list[FileFacts]]:
    return {m: [FileFacts(f"{m}.py", 10, (), (), names)] for m, names in imports.items()}


def brute_gain(adjacency: dict[str, set[str]], edge: tuple[str, str]) -> float:
    modules = list(adjacency)
    before = propagation.cost(propagation.reach(adjacency, modules).values(), len(modules)) or 0.0
    cut = {m: {b for b in bs if (m, b) != edge} for m, bs in adjacency.items()}
    after = propagation.cost(propagation.reach(cut, modules).values(), len(modules)) or 0.0
    return before - after


def close(gain: float, expected: float) -> bool:
    """Equal but for the rounding of each cost to two decimals."""
    return abs(gain - expected) <= 0.011


def test_seven_modules_rank_the_edge_that_pulls_a_subsystem_first() -> None:
    ranked = edges.ranked(read(), 10)
    order = [(e.importer, e.imported) for e in ranked]
    assert order == [
        ("tools", "engine"),
        ("app", "tools"),
        ("engine", "net"),
        ("engine", "store"),
        ("net", "log"),
        ("store", "log"),
        ("tools", "util"),
    ]
    first = ranked[0]
    assert first.names == ("run",)
    assert first.line() == "16.33  tools -> engine  run"


def test_each_gain_is_the_drop_in_propagation_cost_counted_the_long_way() -> None:
    adjacency = {m: {n.split(".")[0] for n in names} for m, names in IMPORTS.items()}
    for e in edges.ranked(read(), 20):
        assert close(e.gain, brute_gain(adjacency, (e.importer, e.imported)))


def test_an_edge_another_path_covers_gains_nothing_and_is_left_out() -> None:
    covered = {(e.importer, e.imported) for e in edges.ranked(read(), 20)}
    assert ("engine", "log") not in covered  # store and net still bring log along
    assert ("app", "util") not in covered  # tools still brings util along


def test_an_edge_from_a_wiring_module_is_never_proposed_as_a_cut() -> None:
    wired = {"board_wiring": ("gateway.GitHubAdapter",), "loop": ("board_wiring.build",)} | IMPORTS
    wired["gateway"] = ("engine.run",)
    pairs = {(e.importer, e.imported) for e in edges.ranked(read(wired), 50)}
    assert ("board_wiring", "gateway") not in pairs
    assert ("loop", "board_wiring") in pairs  # an import of the wiring module is still a candidate
    assert ("gateway", "engine") in pairs  # the cut is sought on the imported module's own edges


def test_a_cycle_is_counted_by_search() -> None:
    looped = {"a": ("b.x",), "b": ("c.y",), "c": ("a.z", "d.w"), "d": ()}
    adjacency = {m: {n.split(".")[0] for n in names} for m, names in looped.items()}
    found = edges.ranked(read(looped), 10)
    assert found
    for e in found:
        assert close(e.gain, brute_gain(adjacency, (e.importer, e.imported)))
    pairs = {(e.importer, e.imported) for e in found}
    assert pairs <= set(itertools.permutations(looped, 2))


def test_the_command_prints_the_edges_it_is_asked_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(quality_command, "_measured_root", lambda *_: tmp_path)
    monkeypatch.setattr(quality_door, "costly_edges", lambda _root, count, **_: edges.ranked(read(), count))
    assert quality_command.quality_command(argparse.Namespace(edges="2")) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1:] == ["16.33  tools -> engine  run", "10.20  app -> tools  slug"]


@pytest.mark.parametrize("count", ["0", "-3", "ten", "2.5"])
def test_a_count_that_is_not_a_whole_number_of_edges_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, count: str
) -> None:
    monkeypatch.chdir(tmp_path)
    measured: list[int] = []
    monkeypatch.setattr(quality_door, "costly_edges", lambda _root, n, **_: measured.append(n))
    with pytest.raises(CliError) as refused:
        quality_command.quality_command(argparse.Namespace(edges=count))
    assert refused.value.exit == Exit.USAGE
    assert "--edges" in str(refused.value)
    assert measured == []  # refused before any file is read
