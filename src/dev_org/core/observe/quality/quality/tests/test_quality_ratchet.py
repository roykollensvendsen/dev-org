"""The quality ratchet: no module may get worse than on the main it started from (issue #1651).

Acceptance A87 asks that a change which worsens a module is refused, naming
the module and the measure. For each module, ``dev-org quality`` counts its
functions over complexity 10 and 20, its files over 800 lines, its imports
that point up the layers, and whether it sits in an import cycle. This test
measures the checkout and the merge-base with main the same way, with
:func:`dev_org.core.observe.quality.quality.measure`, and fails when any of those numbers
rose. The bar is always the merge-base, so no record file is shared between
branches (the reasoning of ADR-DEV-035); an improvement is the next bar.
The whole system is held as well (issue #4104): its SDP breaks may not rise,
and a new module may not bring a function over complexity 10. Nor may more
files take the whole record store, ``Store`` (issue #4369, epic #2917).
"""

from __future__ import annotations

import io
import json
import pathlib
import shutil
import subprocess
import tarfile
import warnings
from dataclasses import replace
from typing import Any

import pytest
from _main_tip import tip_of

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history, ratchet, sublevels
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile
from dev_org.foundation.state.tests.test_architecture_store_contracts import _line_taking_the_whole_store

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).resolve().parents[7]
#: The measured package, relative to the root.
SCOPE = "src/dev_org"
#: The names main may have, tried in order, to find where a branch started.
MAINLINES = ("origin/main", "main")


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)


def base_of(root: pathlib.Path, mainline: tuple[str, ...] = MAINLINES) -> str | None:
    """The commit on main the branch started from, or None when none is known."""
    for ref in mainline:
        done = _git(root, "merge-base", "HEAD", ref)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.decode().strip()
    return None


#: Why the ratchet passes over the commit of the layer-folder move once (ADR-DEV-047).
BEFORE_THE_MOVE = (
    "the base main predates the layer-folder move (ADR-DEV-047): its modules cannot be compared"
    " name by name with the moved ones, so the ratchet skips this once"
)


def before_the_folder_move(root: pathlib.Path, commit: str) -> bool:
    """Whether ``commit`` still has the old flat layout: no ``src/dev_org/foundation/`` folder."""
    return _git(root, "cat-file", "-e", f"{commit}:{SCOPE}/foundation").returncode != 0


def moved_modules(root: pathlib.Path, commit: str) -> dict[str, str]:
    """Each module whose file Git sees renamed since ``commit``, to the module the file now sits in."""
    done = _git(root, "diff", "-M", "--name-status", "-z", commit, "--", SCOPE)
    assert done.returncode == 0, done.stderr.decode()
    fields = done.stdout.decode().split("\0")
    moved: dict[str, str] = {}
    at = 0
    while at < len(fields) - 1:
        status = fields[at]
        if status.startswith("R"):
            old, new = (pathlib.Path(f).relative_to(SCOPE) for f in fields[at + 1 : at + 3])
            moved[quality.module_of(old, CLEAN)] = quality.module_of(new, CLEAN)
            at += 3
        else:
            at += 2
    return moved


def tree_at(root: pathlib.Path, commit: str, into: pathlib.Path) -> pathlib.Path:
    """``src/dev_org`` as it was at ``commit``, unpacked under ``into``."""
    archive = _git(root, "archive", "--format=tar", commit, SCOPE)
    assert archive.returncode == 0, archive.stderr.decode()
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(into, filter="data")
    return into / SCOPE


def measure_at(root: pathlib.Path, commit: str, into: pathlib.Path) -> dict[str, object]:
    """The quality document of ``src/dev_org`` as it was at ``commit``."""
    return quality.measure(tree_at(root, commit, into), adapter=PythonAdapter())


def check_inner_order(base: pathlib.Path, head: pathlib.Path, profile: Profile = CLEAN) -> None:
    """Fail when a layer gained an import up the order the profile names inside it (issue #3147)."""
    adapter = PythonAdapter()
    found = sublevels.rose(
        sublevels.upward_by_layer(base, adapter=adapter, profile=profile),
        sublevels.upward_by_layer(head, adapter=adapter, profile=profile),
    )
    assert not found, "a layer got worse than on main:\n" + "\n".join(found)


def check(base: dict[str, object], head: dict[str, object], moved: dict[str, str] | None = None) -> None:
    """Fail when a module's ratchet measure rose from ``base`` to ``head``, naming the functions to split."""
    found = ratchet.worsenings(base, head, moved)
    assert not found, "a module got worse than on main:\n" + ratchet.describe(base, head, moved)


# --- the whole system (issue #4104) ----------------------------------------


def sdp_rise(base: dict[str, Any], head: dict[str, Any]) -> list[str]:
    """The rise of the system's SDP breaks, with each new break that counts; empty when none rose.

    An old import that turned into a break below ``CLEAR_SDP`` is allowed and
    left out of the rise (issue #5486); ``sdp_allowed`` names it.
    """
    was, now = base["system"].get("sdp_breaks"), head["system"].get("sdp_breaks")
    counted, allowed = ratchet.new_sdp_breaks(base, head)
    if was is None or now is None or now - len(allowed) <= was:
        return []
    return [f"system: sdp_breaks rose from {was} to {now}", *(_sdp_line(e, "new break") for e in counted)]


#: The head of the note naming the allowed breaks, shown as a warning so a passing run still says it.
ALLOWED_SDP = "old imports turned into small SDP breaks, allowed:"


def sdp_allowed(base: dict[str, Any], head: dict[str, Any]) -> list[str]:
    """One line per new break allowed: an import ``base`` had, with a gap below ``CLEAR_SDP``."""
    return [_sdp_line(e, "allowed break") for e in ratchet.new_sdp_breaks(base, head)[1]]


def _sdp_line(e: dict[str, Any], kind: str) -> str:
    return f"  {kind}: {e['from']} (instability {e['from_I']}) imports {e['to']} (instability {e['to_I']})"


def _held(entry: dict[str, Any]) -> tuple[str, int]:
    """A function's name without its path, and its complexity: what a moved or copied function keeps."""
    return str(entry["function"]).rsplit(":", 1)[-1], int(entry["complexity"])


def new_module_complexity(
    base: dict[str, Any], head: dict[str, Any], moved: dict[str, str] | None = None
) -> list[str]:
    """Each function over complexity 10 in a module ``base`` did not have and no file moved into.

    A function main already held over 10 somewhere, with the same name and
    complexity, is left out, so carrying a file into a new module is no rise.
    """
    known = {m["module"] for m in base["modules"]} | set((moved or {}).values())
    held = {_held(e) for m in base["modules"] for e in m.get("complex", {}).get("over_10", [])}
    fresh = [m for m in head["modules"] if m["module"] not in known]
    return [
        f"new module {m['module']}: {e['function']} has complexity {e['complexity']}, over 10"
        for m in fresh
        for e in m.get("complex", {}).get("over_10", [])
        if _held(e) not in held
    ]


#: What a refused upward rise asks for (issue #4882).
UPWARD_ADVICE = "  place a new module in its layer in src/dev_org/core/observe/quality/quality/profile.py, or cut the import"


def _upward(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [line for m in doc["modules"] for line in m.get("upward_lines", ())]


def _upward_line(e: dict[str, Any]) -> str:
    return f"  upward: {e['file']}:{e['line']} imports {e['to']} ({e['from_layer']} -> {e['to_layer']})"


def upward_rise(base: dict[str, Any], head: dict[str, Any]) -> list[str]:
    """A rise of the system's upward imports or a worse coupling grade, naming the new upward imports."""
    was, now = len(_upward(base)), len(_upward(head))
    old, new = base["system"]["grades"].get("coupling"), head["system"]["grades"].get("coupling")
    worse_grade = bool(old and new and new > old)
    if now <= was and not worse_grade:
        return []
    held = {(e["file"], e["to"]) for e in _upward(base)}
    fresh = [_upward_line(e) for e in _upward(head) if (e["file"], e["to"]) not in held]
    return [f"system: upward imports {was} -> {now}, coupling grade {old} -> {new}", *fresh, UPWARD_ADVICE]


def check_system(
    base: dict[str, Any],
    head: dict[str, Any],
    moved: dict[str, str] | None = None,
    tip: dict[str, Any] | None = None,
) -> None:
    """Fail when the system got worse; the cost bar is the lower of ``base`` and ``tip`` (issue #5715)."""
    allowed = sdp_allowed(base, head)
    if allowed:
        warnings.warn("\n".join([ALLOWED_SDP, *allowed]), stacklevel=2)
    found = sdp_rise(base, head) + upward_rise(base, head) + ratchet.cost_rise(base, head, tip=tip)
    found += new_module_complexity(base, head, moved)
    assert not found, "the system got worse than on main:\n" + "\n".join(found + allowed)


# --- the files that take the whole Store (issue #4369, epic #2917) ---------


def whole_store_holders(src: pathlib.Path) -> list[str]:
    """The ``whole_store`` list of ``dev-org quality --json`` for a tree, the joining files left out."""
    adapter = PythonAdapter()
    found = history.whole_store([adapter.read(src, path) for path in adapter.files(src)])
    assert found is not None, "the language adapter could not tell a file's imports"
    return found


def whole_store_rise(base: pathlib.Path, head: pathlib.Path) -> list[str]:
    """The rise of the system's ``whole_store`` count, naming each new holder by file and line."""
    was, now = whole_store_holders(base), whole_store_holders(head)
    if len(now) <= len(was):
        return []
    new = [name for name in now if name not in was]
    named = ", ".join(f"{SCOPE}/{name}:{_store_line(head / name)} takes Store" for name in new)
    return [f"whole_store rose from {len(was)} to {len(now)} ({named})"]


def _store_line(path: pathlib.Path) -> int | None:
    return _line_taking_the_whole_store(path.read_text(encoding="utf-8"))


def check_whole_store(base: pathlib.Path, head: pathlib.Path) -> None:
    """Fail when more files take the whole ``Store`` on ``head`` than on ``base``."""
    found = whole_store_rise(base, head)
    assert not found, "the system got worse than on main:\n" + "\n".join(found)


# --- a seeded repository --------------------------------------------------

COMPLEX = (
    "def f(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(12)) + "    return 0\n"
)
SIMPLE = "def f(x):\n    return x\n"


def _commit(repo: pathlib.Path, files: dict[str, str], message: str) -> None:
    for rel, text in files.items():
        path = repo / SCOPE / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    assert _git(repo, "commit", "-q", "-m", message).returncode == 0


#: The store's package holds code, as the real one does: an empty init there only groups (ADR-DEV-047).
INIT = "foundation/state/__init__.py"


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git repository with main holding a simple ``core.a`` and a ``state`` package."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _commit(repo, {"core/__init__.py": "", "core/a.py": SIMPLE, INIT: "class Store:\n    pass\n"}, "main")
    return repo


def _compare(repo: pathlib.Path, tmp_path: pathlib.Path) -> list[tuple[str, str, int, int]]:
    base = base_of(repo, ("main",))
    assert base
    before = measure_at(repo, base, tmp_path / "base")
    head = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    return ratchet.worsenings(before, head, moved_modules(repo, base))


def test_a_seeded_worsening_is_refused_naming_module_measure_and_values(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _git(repo, "checkout", "-q", "-b", "worse")
    _commit(repo, {"core/a.py": COMPLEX, INIT: "from dev_org.core import a\n"}, "worse")
    found = _compare(repo, tmp_path)
    assert ("core.a", "over_10", 0, 1) in found
    assert ("foundation.state", "upward_imports", 0, 1) in found
    with pytest.raises(AssertionError) as refused:
        check(
            measure_at(repo, "main", tmp_path / "main"),
            quality.measure(repo / SCOPE, adapter=PythonAdapter()),
        )
    assert "module core.a: over_10 rose from 0 to 1" in str(refused.value)
    assert "module foundation.state: upward_imports rose from 0 to 1" in str(refused.value)


def test_the_report_names_each_upward_import_by_file_line_target_and_layers(repo: pathlib.Path) -> None:
    """Each module record lists its upward imports, as many as ``upward_imports`` counts (issue #2509)."""
    _commit(repo, {INIT: "import json\n\nfrom dev_org.core import a\n"}, "upward")
    doc = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    state = next(m for m in doc["modules"] if m["module"] == "foundation.state")
    assert state["upward_lines"] == [
        {
            "file": "foundation/state/__init__.py",
            "line": 3,
            "name": "core.a",
            "to": "core.a",
            "from_layer": "state",
            "to_layer": "core",
        }
    ]
    assert all(m["upward_imports"] == len(m["upward_lines"]) for m in doc["modules"])


def test_a_refused_upward_import_names_its_file_line_and_target(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The ratchet's message says which new import to fix, and leaves out one main already held."""
    held = "from dev_org.core import a\n"
    _commit(repo, {INIT: held}, "main holds one upward import")
    _git(repo, "checkout", "-q", "-b", "upward")
    _commit(repo, {INIT: held + "\n\nimport dev_org.core.b\n"}, "one more")
    _commit(repo, {"core/b.py": SIMPLE}, "the imported module")
    message = _refusal(repo, tmp_path)
    rose = "module foundation.state: upward_imports rose from 1 to 2"
    assert f"{rose} (fix: foundation/state/__init__.py:4 imports core.b)" in message


def test_a_new_module_left_out_of_its_layer_is_refused_by_the_system_check(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A new module the layer map misses falls to the bottom, and its imports up are refused (issue #4882)."""
    _git(repo, "checkout", "-q", "-b", "unplaced")
    _commit(repo, {"fresh_entry.py": "from dev_org.core import a\n"}, "a module with no layer")
    base = measure_at(repo, "main", tmp_path / "main")
    head = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    assert check(base, head) is None
    with pytest.raises(AssertionError) as refused:
        check_system(base, head)
    message = str(refused.value)
    assert "system: upward imports 0 -> 1" in message
    assert "upward: fresh_entry.py:1 imports core.a (support -> core)" in message
    assert UPWARD_ADVICE in message


def test_an_import_cycle_is_a_worsening(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "cycle")
    _commit(
        repo, {"core/a.py": "from dev_org.core import b\n", "core/b.py": "from dev_org.core import a\n"}, "c"
    )
    assert ("core.a", "in_cycle", 0, 1) in _compare(repo, tmp_path)


def test_an_improvement_passes_and_becomes_the_next_bar(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _commit(repo, {"core/a.py": COMPLEX}, "main grows complex")
    _git(repo, "checkout", "-q", "-b", "better")
    _commit(repo, {"core/a.py": SIMPLE, "core/new.py": COMPLEX}, "better, plus a new module")
    assert _compare(repo, tmp_path / "first") == []
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "better")
    _git(repo, "checkout", "-q", "-b", "next")
    _commit(repo, {"core/a.py": COMPLEX}, "worse again")
    assert _compare(repo, tmp_path / "second") == [("core.a", "over_10", 0, 1)]


def test_files_moved_into_a_folder_bring_their_bar_with_them(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Moving ``core/a.py`` and ``core/a_rate.py`` into ``core/a/`` changes no code (PR #2038)."""
    _commit(repo, {"core/a.py": COMPLEX, "core/a_rate.py": COMPLEX}, "main holds two complex modules")
    _git(repo, "checkout", "-q", "-b", "folder")
    (repo / SCOPE / "core/a").mkdir()
    _git(repo, "mv", f"{SCOPE}/core/a.py", f"{SCOPE}/core/a/events.py")
    _git(repo, "mv", f"{SCOPE}/core/a_rate.py", f"{SCOPE}/core/a/rate.py")
    _commit(repo, {"core/a/__init__.py": ""}, "give the module a folder")
    assert _compare(repo, tmp_path / "moved") == []
    _commit(repo, {"core/a/hourly.py": COMPLEX}, "and a new complex file inside it")
    assert _compare(repo, tmp_path / "grown") == [("core.a", "over_10", 2, 3)]


PADDING = "".join(f"# line {i} that no change touches\n" for i in range(80))


def branches(count: int, name: str = "f") -> str:
    """A function of complexity ``count + 1``, after lines that keep a changed file a rename to Git."""
    return (
        PADDING
        + f"def {name}(x):\n"
        + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(count))
        + "    return 0\n"
    )


@pytest.fixture
def folder(repo: pathlib.Path) -> pathlib.Path:
    """Main holds ``core/a.py`` with one complex function and a folder ``core/b/`` with none (issue #2045)."""
    _commit(repo, {"core/a.py": branches(12), "core/b/__init__.py": "", "core/b/c.py": SIMPLE}, "main")
    _git(repo, "checkout", "-q", "-b", "move")
    _git(repo, "mv", f"{SCOPE}/core/a.py", f"{SCOPE}/core/b/a.py")
    return repo


def _refusal(repo: pathlib.Path, tmp_path: pathlib.Path) -> str:
    base = base_of(repo, ("main",))
    assert base
    with pytest.raises(AssertionError) as refused:
        check(
            measure_at(repo, base, tmp_path / "base"),
            quality.measure(repo / SCOPE, adapter=PythonAdapter()),
            moved_modules(repo, base),
        )
    return str(refused.value)


def test_a_file_only_moved_into_an_existing_folder_is_not_refused(
    folder: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _commit(folder, {}, "move a.py into the b folder")
    assert _compare(folder, tmp_path) == []


def test_a_move_that_raises_complexity_is_refused_naming_the_function(
    folder: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _commit(folder, {"core/b/a.py": branches(14)}, "move and raise f from 13 to 15")
    assert _compare(folder, tmp_path / "cmp") == []  # still one function over 10: no count rose
    _commit(folder, {"core/b/c.py": branches(12, "g")}, "and a new complex function")
    assert _compare(folder, tmp_path / "grown") == [("core.b", "over_10", 1, 2)]
    message = _refusal(folder, tmp_path / "refused")
    assert "module core.b: over_10 rose from 1 to 2" in message
    assert "core/b/c.py:g (13)" in message
    assert "core/b/a.py:f (15)" in message  # its complexity changed, so it is named too


def test_a_new_complex_function_beside_a_moved_file_is_the_only_one_named(
    folder: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _commit(folder, {"core/b/c.py": branches(12, "g")}, "move, and add a complex function to the folder")
    assert _compare(folder, tmp_path / "cmp") == [("core.b", "over_10", 1, 2)]
    message = _refusal(folder, tmp_path / "refused")
    assert "module core.b: over_10 rose from 1 to 2 (split: core/b/c.py:g (13))" in message


def test_a_moved_function_raised_over_twenty_is_named(folder: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _commit(folder, {"core/b/a.py": branches(25)}, "move and make f far more complex")
    assert _compare(folder, tmp_path / "cmp") == [("core.b", "over_20", 0, 1)]
    assert "module core.b: over_20 rose from 0 to 1 (split: core/b/a.py:f (26))" in _refusal(
        folder, tmp_path / "refused"
    )


# --- shortcuts from an interface into an adapter (issue #3505) ------------

#: A command module that imports one adapter straight past the core.
ONE_SHORTCUT = "from dev_org.adapters.gateway import hub\n"
#: The same module with a second shortcut on line 4.
TWO_SHORTCUTS = ONE_SHORTCUT + "\n\nfrom dev_org.adapters.agents import engine\n"


@pytest.fixture
def interface(repo: pathlib.Path) -> pathlib.Path:
    """Main holds a command ``entries.commands.ship`` with one shortcut into the gateway."""
    files = {
        "entries/commands/__init__.py": "",
        "entries/commands/ship.py": ONE_SHORTCUT,
        "adapters/gateway/__init__.py": "",
        "adapters/gateway/hub.py": SIMPLE,
        "adapters/agents/__init__.py": "",
        "adapters/agents/engine.py": SIMPLE,
    }
    _commit(repo, files, "main holds one shortcut")
    return repo


def test_a_new_shortcut_is_refused_with_its_line(interface: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(interface, "checkout", "-q", "-b", "shortcut")
    _commit(interface, {"entries/commands/ship.py": TWO_SHORTCUTS}, "one more shortcut")
    assert _compare(interface, tmp_path / "cmp") == [("entries.commands.ship", "shortcuts", 1, 2)]
    message = _refusal(interface, tmp_path / "refused")
    rose = "module entries.commands.ship: shortcuts rose from 1 to 2"
    assert f"{rose} (fix: entries/commands/ship.py:4 imports adapters.agents)" in message
    assert "adapters.gateway.hub" not in message  # main already held that one


def test_a_removed_shortcut_passes(interface: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(interface, "checkout", "-q", "-b", "fewer")
    _commit(interface, {"entries/commands/ship.py": SIMPLE}, "the shortcut is gone")
    _commit(interface, {"entries/commands/dock.py": ONE_SHORTCUT}, "a new command brings its own shortcut")
    assert _compare(interface, tmp_path / "first") == []  # the new module sets its own bar
    _git(interface, "checkout", "-q", "main")
    _git(interface, "merge", "-q", "--ff-only", "fewer")
    _git(interface, "checkout", "-q", "-b", "back")
    _commit(interface, {"entries/commands/ship.py": ONE_SHORTCUT}, "the shortcut comes back")
    assert _compare(interface, tmp_path / "second") == [("entries.commands.ship", "shortcuts", 0, 1)]


def test_the_module_map_names_every_measure_the_ratchet_holds() -> None:
    """The design note's ratchet section lists each held measure, shortcuts included (issue #3545)."""
    note = (ROOT / "docs/design/module-map.md").read_text(encoding="utf-8")
    section = note.split("The quality ratchet (issue #1651", 1)[1].split("\n## ", 1)[0]
    missing = [name for name in (*ratchet.RATCHET_MEASURES, "shortcut_lines") if f"`{name}`" not in section]
    assert not missing, f"the module map's ratchet section leaves out {missing}"


# --- the order inside one layer (issue #3147) -----------------------------

#: A made-up inner order of the core: ``core.a`` at the bottom, ``core.b`` above it.
ORDERED = replace(CLEAN, sublevels={"core": (("core.a",), ("core.b",))})


def _inner_order(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    base = base_of(repo, ("main",))
    assert base
    check_inner_order(tree_at(repo, base, tmp_path / "base"), repo / SCOPE, ORDERED)


def test_a_new_import_up_the_inner_order_is_refused_naming_its_line(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _commit(repo, {"core/b.py": SIMPLE}, "main holds both, in order")
    _git(repo, "checkout", "-q", "-b", "upward")
    _commit(repo, {"core/a.py": "import json\n\n\nfrom dev_org.core import b\n"}, "a imports up")
    with pytest.raises(AssertionError) as refused:
        _inner_order(repo, tmp_path)
    rose = "layer core: upward sub-level imports rose from 0 to 1"
    assert f"{rose} (fix: core/a.py:4 imports core.b)" in str(refused.value)


def test_keeping_or_lowering_the_inner_order_count_passes(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _commit(repo, {"core/a.py": "from dev_org.core import b\n", "core/b.py": SIMPLE}, "main holds one")
    _git(repo, "checkout", "-q", "-b", "same")
    _commit(repo, {"core/a.py": "import json\n\nfrom dev_org.core import b\n"}, "moved down a line")
    _inner_order(repo, tmp_path / "kept")
    _commit(repo, {"core/a.py": SIMPLE}, "and gone")
    _inner_order(repo, tmp_path / "lowered")


# --- the whole system: SDP breaks and new modules (issue #4104) ------------

#: ``core.a``, used by ``core.c`` and ``core.d``, imports ``core.b``, which imports ``core.e``.
CHAIN = {
    "core/e.py": SIMPLE,
    "core/b.py": "from dev_org.core import e\n",
    "core/c.py": "from dev_org.core import a\n",
    "core/d.py": "from dev_org.core import a\n",
}


def _system(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    base = base_of(repo, ("main",))
    assert base
    head = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    check_system(measure_at(repo, base, tmp_path / "base"), head, moved_modules(repo, base))


def _system_refusal(repo: pathlib.Path, tmp_path: pathlib.Path) -> str:
    with pytest.raises(AssertionError) as refused:
        _system(repo, tmp_path)
    return str(refused.value)


def test_a_new_sdp_break_is_refused_naming_both_modules_and_their_instability(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _commit(repo, CHAIN, "main holds the chain, with no break")
    _git(repo, "checkout", "-q", "-b", "sdp")
    _commit(repo, {"core/a.py": "from dev_org.core import b\n"}, "the stable a imports the less stable b")
    message = _system_refusal(repo, tmp_path)
    assert "system: sdp_breaks rose from 0 to 1" in message
    assert "new break: core.a (instability 0.33) imports core.b (instability 0.5)" in message


def test_a_new_module_with_a_function_over_ten_is_refused_naming_it(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _git(repo, "checkout", "-q", "-b", "fresh")
    _commit(repo, {"core/fresh.py": COMPLEX}, "a new module brings a complex function")
    assert _compare(repo, tmp_path / "modules") == []  # the module bar alone lets it in
    message = _system_refusal(repo, tmp_path / "system")
    assert "new module core.fresh: core/fresh.py:f has complexity 13, over 10" in message


def test_keeping_or_lowering_both_system_measures_passes(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _commit(repo, {**CHAIN, "core/a.py": "from dev_org.core import b\n"}, "main holds one break")
    _commit(repo, {"core/old.py": COMPLEX}, "and one complex function")
    _git(repo, "checkout", "-q", "-b", "same")
    _git(repo, "mv", f"{SCOPE}/core/old.py", f"{SCOPE}/core/kept.py")
    _commit(repo, {"core/fresh.py": SIMPLE}, "a moved file and a simple new module")
    _system(repo, tmp_path / "kept")
    _commit(repo, {"core/a.py": SIMPLE}, "the break is gone")
    _system(repo, tmp_path / "lowered")


def test_the_module_map_names_the_system_measures_the_ratchet_holds() -> None:
    note = (ROOT / "docs/design/module-map.md").read_text(encoding="utf-8")
    section = note.split("The quality ratchet (issue #1651", 1)[1].split("\n## ", 1)[0]
    assert "`sdp_breaks`" in section
    assert "a new module may not bring a function over complexity 10" in " ".join(section.split())


# --- the whole Store (issue #4369) ------------------------------------------

WIDE = '"""Takes it all."""\n\nfrom dev_org.foundation.state.store import Store\n'
NARROW = "from dev_org.foundation.state.store import TaskStore\n"
ROOTS = ("service/loop/service.py", "entries/api/rest/service.py", "entries/api/mcp/service.py")


def _whole_store(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    base = base_of(repo, ("main",))
    assert base
    check_whole_store(tree_at(repo, base, tmp_path), repo / SCOPE)


def test_a_new_whole_store_holder_is_refused_naming_its_file_and_line(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _commit(repo, {"core/old.py": WIDE}, "main holds one holder")
    _git(repo, "checkout", "-q", "-b", "wider")
    _commit(repo, {"core/x.py": WIDE}, "a second file takes the whole store")
    with pytest.raises(AssertionError) as refused:
        _whole_store(repo, tmp_path)
    assert "whole_store rose from 1 to 2 (src/dev_org/core/x.py:3 takes Store)" in str(refused.value)


def test_keeping_or_lowering_the_whole_store_count_passes(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _commit(repo, {"core/old.py": WIDE}, "main holds one holder")
    _git(repo, "checkout", "-q", "-b", "same")
    # The files that join dev-org's parts together, and the store's own, are not counted.
    joins = {**dict.fromkeys(ROOTS, WIDE), "foundation/state/inner.py": WIDE}
    _commit(repo, {**joins, "core/narrow.py": NARROW}, "composition roots and a narrow file")
    _whole_store(repo, tmp_path / "kept")
    _commit(repo, {"core/old.py": NARROW}, "the holder narrowed")
    _whole_store(repo, tmp_path / "lowered")


def test_every_new_whole_store_holder_is_named_in_one_refusal(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _git(repo, "checkout", "-q", "-b", "two-wider")
    _commit(repo, {"core/x.py": WIDE, "core/y.py": WIDE}, "two files take the whole store")
    with pytest.raises(AssertionError) as refused:
        _whole_store(repo, tmp_path)
    named = "src/dev_org/core/x.py:3 takes Store, src/dev_org/core/y.py:3 takes Store"
    expected = f"whole_store rose from 0 to 2 ({named})"
    assert expected in str(refused.value)


def test_composition_roots_taking_the_whole_store_are_no_new_holders(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _git(repo, "checkout", "-q", "-b", "roots")
    _commit(repo, dict.fromkeys(ROOTS, WIDE), "the roots")
    assert whole_store_holders(repo / SCOPE) == []
    _whole_store(repo, tmp_path)


def test_the_module_map_says_the_ratchet_holds_whole_store() -> None:
    note = (ROOT / "docs/design/module-map.md").read_text(encoding="utf-8")
    section = note.split("The quality ratchet (issue #1651", 1)[1].split("\n## ", 1)[0]
    assert "`whole_store`" in section
    assert "issue #4369" in section


# --- the real checkout ----------------------------------------------------


@pytest.fixture(scope="module")
def head() -> dict[str, Any]:
    """The quality document of this checkout, measured once for the tests below."""
    return quality.measure(ROOT / SCOPE, adapter=PythonAdapter())


@pytest.fixture(scope="module")
def mainline(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], dict[str, str]]:
    """The quality document at the merge-base with main, and the modules moved since, measured once."""
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the quality ratchet")
    if before_the_folder_move(ROOT, base):
        pytest.skip(BEFORE_THE_MOVE)
    return measure_at(ROOT, base, tmp_path_factory.mktemp("base")), moved_modules(ROOT, base)


def test_no_module_is_worse_than_on_the_main_it_started_from(
    head: dict[str, Any], mainline: tuple[dict[str, Any], dict[str, str]]
) -> None:
    """The guard on this repository: CI runs it in the normal suite (acceptance A87)."""
    base, moved = mainline
    check(base, head, moved)


def test_the_system_is_no_worse_than_on_the_main_it_started_from(
    head: dict[str, Any], mainline: tuple[dict[str, Any], dict[str, str]], tmp_path: pathlib.Path
) -> None:
    """No new SDP break, no new module over complexity 10 (issue #4104), no cost above today's main."""
    base, moved = mainline
    check_system(base, head, moved, tip_of(ROOT, lambda commit: measure_at(ROOT, commit, tmp_path)))


def test_the_stop_command_costs_less_coupling_than_with_the_attempts_package(
    head: dict[str, Any], tmp_path: pathlib.Path
) -> None:
    """Putting the stop's old import back raises the propagation cost (issue #4489)."""
    old = tmp_path / "dev_org"
    shutil.copytree(ROOT / SCOPE, old, ignore=shutil.ignore_patterns("__pycache__"))
    stop = old / "entries" / "commands" / "stop" / "stop_issue.py"
    now = stop.read_text(encoding="utf-8")
    delivery = "from dev_org.service.delivery."
    was = now.replace(f"{delivery}attempt_records import", f"{delivery}attempts.records import")
    assert was != now
    stop.write_text(was, encoding="utf-8")
    before = quality.measure(old, adapter=PythonAdapter())
    assert head["system"]["propagation_cost"] < before["system"]["propagation_cost"]


def test_no_more_files_take_the_whole_store_than_on_main(tmp_path: pathlib.Path) -> None:
    """The system's ``whole_store`` count may not rise while epic #2917 narrows it (issue #4369)."""
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the quality ratchet")
    check_whole_store(tree_at(ROOT, base, tmp_path), ROOT / SCOPE)


def test_no_layer_gains_an_import_up_its_inner_order(tmp_path: pathlib.Path) -> None:
    """The same guard for the order the module map gives inside a layer (issue #3147)."""
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the quality ratchet")
    check_inner_order(tree_at(ROOT, base, tmp_path), ROOT / SCOPE)


def test_no_function_in_the_system_is_over_complexity_twenty(head: dict[str, Any]) -> None:
    """None is left (issue #2784), and the ratchet above would let a brand-new module bring one in."""
    over = [module["module"] for module in head["modules"] if module["over_20"]]
    assert head["system"]["over_20"] == 0, f"modules with a function over complexity 20: {over}"


# --- coverage (issue #5095) -------------------------------------------------

#: Said once when either side has no coverage file, so a missing one is never read as 0 (BOX-R6).
NOT_MEASURED = "coverage was not measured on both sides; the coverage measure is skipped"


def check_coverage(base: pathlib.Path, head: pathlib.Path) -> str | None:
    """Fail when a module's coverage fell by over one point; the note when a side has no ``coverage.json``."""
    files = [tree / "coverage.json" for tree in (base, head)]
    if not all(f.is_file() for f in files):
        return NOT_MEASURED
    old, new = (
        quality.measure(tree / SCOPE, adapter=PythonAdapter(), coverage=_coverage_map(f, tree))
        for tree, f in zip((base, head), files, strict=True)
    )
    found = ratchet.coverage_falls(old, new)
    assert not found, "a module's coverage fell below main:\n" + "\n".join(found)
    return None


def _coverage_map(report: pathlib.Path, tree: pathlib.Path) -> dict[str, Any]:
    """coverage.py's file map from ``report``, keyed by paths under ``tree``."""
    files = json.loads(report.read_text())["files"]
    return {str(tree / name): entry for name, entry in files.items()}


def _seed(tree: pathlib.Path, covered: int | None) -> pathlib.Path:
    """A one-module tree, with a coverage file of ``covered`` of 100 lines unless None."""
    (tree / SCOPE / "core" / "a").mkdir(parents=True)
    (tree / SCOPE / "core" / "a" / "x.py").write_text(SIMPLE)
    if covered is not None:
        summary = {"num_statements": 100, "covered_lines": covered, "num_branches": 0, "covered_branches": 0}
        report = {"files": {f"{SCOPE}/core/a/x.py": {"summary": summary}}}
        (tree / "coverage.json").write_text(json.dumps(report))
    return tree


def test_a_fall_in_module_coverage_is_refused_naming_the_old_and_new_value(tmp_path: pathlib.Path) -> None:
    """Criterion 1: 82% on main and 79% here is refused; a fall of one point passes."""
    base = _seed(tmp_path / "base", 82)
    with pytest.raises(AssertionError, match=r"module core\.a: coverage fell from 82% to 79%"):
        check_coverage(base, _seed(tmp_path / "head", 79))
    assert check_coverage(base, _seed(tmp_path / "near", 81)) is None


def test_a_side_without_a_coverage_file_skips_coverage_and_says_so(tmp_path: pathlib.Path) -> None:
    """Criterion 2: a missing coverage file is unmeasured, never 0, on either side."""
    measured = _seed(tmp_path / "measured", 82)
    unmeasured = _seed(tmp_path / "unmeasured", None)
    assert check_coverage(unmeasured, measured) == NOT_MEASURED
    assert check_coverage(measured, unmeasured) == NOT_MEASURED


def test_the_module_map_says_the_ratchet_holds_coverage_only_when_measured() -> None:
    """The design note's ratchet section names coverage and its rule for a missing file (issue #5278)."""
    note = (ROOT / "docs/design/module-map.md").read_text(encoding="utf-8")
    section = note.split("The quality ratchet (issue #1651", 1)[1].split("\n## ", 1)[0]
    assert "`coverage`" in section
    assert "`coverage.json`" in section
    assert "never reads a missing file as 0" in section


def test_no_module_coverage_fell_below_the_main_it_started_from(tmp_path: pathlib.Path) -> None:
    """The guard on this checkout, run when both it and its merge-base carry a coverage file."""
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base")
    tree_at(ROOT, base, tmp_path)
    shown = _git(ROOT, "show", f"{base}:coverage.json")
    if shown.returncode == 0:
        (tmp_path / "coverage.json").write_bytes(shown.stdout)
    note = check_coverage(tmp_path, ROOT)
    if note:
        pytest.skip(note)
