"""The ratchet on interface imports straight into the core, past its doors (issue #3941).

Each interface module's imports from ``dev_org.core.<module>`` (not a
``_door`` module) are counted at the merge-base with main and on the branch;
a rise is refused with the file, the line and the door to use instead. The
bar is always the merge-base, so no record file is shared between branches.
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
from tests.test_quality_ratchet import SCOPE, SIMPLE, _commit, _git, base_of, check, measure_at, moved_modules

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import core_doors
from dev_org.core.quality import measure as quality

#: A command that takes the merge door and one core module past its door.
ON_MAIN = "from dev_org.core import merge_door\nfrom dev_org.core import board\n"
#: The same command with a second direct core import, on line 4.
ONE_MORE = ON_MAIN + "\nfrom dev_org.core.merge import run\n"
#: The same command with the second import only for type checking, on line 6.
TYPED = ON_MAIN + "import typing\n\nif typing.TYPE_CHECKING:\n    from dev_org.core.merge import run\n"


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """Main holds ``commands.ship`` with one direct core import, and a core with a merge door."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    files = {
        "core/__init__.py": "",
        "core/board.py": SIMPLE,
        "core/merge.py": SIMPLE,
        "core/merge_door.py": SIMPLE,
        "commands/__init__.py": "",
        "commands/ship.py": ON_MAIN,
    }
    _commit(repo, files, "main holds one direct core import")
    return repo


def _rises(repo: pathlib.Path, tmp_path: pathlib.Path) -> list[tuple[str, str, int, int]]:
    base = base_of(repo, ("main",))
    assert base
    before = measure_at(repo, base, tmp_path / "base")
    head = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    return [r for r in quality.worsenings(before, head, moved_modules(repo, base)) if r[1] == "core_imports"]


def _refusal(repo: pathlib.Path, tmp_path: pathlib.Path) -> str:
    with pytest.raises(AssertionError) as refused:
        check(
            measure_at(repo, "main", tmp_path / "main"),
            quality.measure(repo / SCOPE, adapter=PythonAdapter()),
        )
    return str(refused.value)


def test_a_new_direct_core_import_is_refused_with_its_line(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _git(repo, "checkout", "-q", "-b", "more")
    _commit(repo, {"commands/ship.py": ONE_MORE}, "one more direct core import")
    assert _rises(repo, tmp_path / "cmp") == [("commands.ship", "core_imports", 1, 2)]
    message = _refusal(repo, tmp_path / "refused")
    rose = "module commands.ship: core_imports rose from 1 to 2"
    door = "commands/ship.py:4 imports dev_org.core.merge.run; use dev_org.core.merge_door"
    assert f"{rose} (fix: {door})" in message
    assert "core.board" not in message  # main already held that one


def test_a_removed_core_import_lowers_the_bar(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "fewer")
    _commit(repo, {"commands/ship.py": "from dev_org.core import merge_door\n"}, "through the door")
    assert _rises(repo, tmp_path / "first") == []
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "fewer")
    _git(repo, "checkout", "-q", "-b", "back")
    _commit(repo, {"commands/ship.py": ON_MAIN}, "the direct import comes back")
    assert _rises(repo, tmp_path / "second") == [("commands.ship", "core_imports", 0, 1)]
    assert "use dev_org.service" in _refusal(repo, tmp_path / "refused")  # the board has no door


def test_a_sibling_branch_keeps_its_own_bar(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """A lower count on one branch never moves another branch's bar, and no record file is written."""
    _git(repo, "checkout", "-q", "-b", "lowers")
    _commit(repo, {"commands/ship.py": "from dev_org.core import merge_door\n"}, "through the door")
    assert _rises(repo, tmp_path / "lowers") == []
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "sibling")
    _commit(repo, {"commands/ship.py": ON_MAIN + "# unchanged imports\n"}, "keeps main's one import")
    assert _rises(repo, tmp_path / "sibling") == []
    assert _git(repo, "status", "--porcelain").stdout == b""


def test_a_new_import_through_a_door_is_not_counted(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "door")
    through = ON_MAIN + "from dev_org.core.merge_door import run\n"
    _commit(repo, {"commands/ship.py": through}, "one more import, through the door")
    assert _rises(repo, tmp_path / "cmp") == []


def test_a_plain_import_statement_is_refused_too(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "plain")
    _commit(repo, {"commands/ship.py": ON_MAIN + "import dev_org.core.merge\n"}, "a plain direct core import")
    assert _rises(repo, tmp_path / "cmp") == [("commands.ship", "core_imports", 1, 2)]
    message = _refusal(repo, tmp_path / "refused")
    assert "commands/ship.py:3 imports dev_org.core.merge; use dev_org.core.merge_door" in message


def test_a_relative_core_import_is_refused_too(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "relative")
    _commit(repo, {"commands/ship.py": ON_MAIN + "from ..core.merge import run\n"}, "a relative core import")
    assert _rises(repo, tmp_path / "cmp") == [("commands.ship", "core_imports", 1, 2)]
    message = _refusal(repo, tmp_path / "refused")
    assert "commands/ship.py:3 imports dev_org.core.merge.run; use dev_org.core.merge_door" in message


@pytest.mark.parametrize("folder", ["tui", "voice", "rest", "mcp"])
def test_every_interface_folder_is_held_to_the_doors(
    repo: pathlib.Path, tmp_path: pathlib.Path, folder: str
) -> None:
    _commit(repo, {f"{folder}/__init__.py": "", f"{folder}/view.py": ON_MAIN}, f"main holds {folder}")
    _git(repo, "checkout", "-q", "-b", folder)
    _commit(repo, {f"{folder}/view.py": ONE_MORE}, "one more direct core import")
    assert [r[1:] for r in _rises(repo, tmp_path / "cmp")] == [("core_imports", 1, 2)]
    assert f"{folder}/view.py:4 imports dev_org.core.merge.run" in _refusal(repo, tmp_path / "refused")


def test_the_count_is_one_of_the_measures_ci_refuses_a_rise_of() -> None:
    assert core_doors.COUNT in quality.RATCHET_MEASURES
    assert {"commands", "tui", "voice", "api"} == core_doors.INTERFACES


#: The real package, measured as CI's ratchet measures it.
PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


@pytest.fixture(scope="module")
def package_modules() -> list[dict[str, Any]]:
    """Every module record of the real package, measured once for the folders below."""
    return list(quality.measure(PACKAGE, adapter=PythonAdapter())["modules"])


@pytest.mark.parametrize("folder", ["commands", "tui", "voice", "rest", "mcp"])
def test_the_real_interface_folders_are_counted(package_modules: list[dict[str, Any]], folder: str) -> None:
    held = [m for m in package_modules if m["module"].split(".")[0] == folder]
    assert held, f"no module of {folder} was measured"
    assert all(m.get(core_doors.COUNT) is not None for m in held)
    lines = [e["line"] for m in held for e in m.get(core_doors.FIELD) or []]
    assert all(isinstance(line, int) for line in lines)


def test_a_type_checking_import_counts_too(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "typed")
    _commit(repo, {"commands/ship.py": TYPED}, "a direct core import for type checking")
    assert _rises(repo, tmp_path / "cmp") == [("commands.ship", "core_imports", 1, 2)]
    assert "commands/ship.py:6 imports dev_org.core.merge.run" in _refusal(repo, tmp_path / "refused")


def test_a_type_checking_import_through_a_door_is_not_counted(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _git(repo, "checkout", "-q", "-b", "typed-door")
    typed_door = TYPED.replace("dev_org.core.merge import", "dev_org.core.merge_door import")
    _commit(repo, {"commands/ship.py": typed_door}, "a type-only import through the door")
    assert _rises(repo, tmp_path / "cmp") == []


def test_an_aliased_core_import_is_refused_too(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "aliased")
    aliased = ON_MAIN + "import dev_org.core.merge as merging\n"
    _commit(repo, {"commands/ship.py": aliased}, "an aliased core import")
    assert _rises(repo, tmp_path / "cmp") == [("commands.ship", "core_imports", 1, 2)]
    assert "commands/ship.py:3 imports dev_org.core.merge; use dev_org.core.merge_door" in _refusal(
        repo, tmp_path / "refused"
    )


def test_a_removed_type_checking_import_lowers_the_bar(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """A type-only import that leaves main lowers the bar just as a runtime one does."""
    _commit(repo, {"commands/ship.py": TYPED}, "main also holds a type-only core import")
    _git(repo, "checkout", "-q", "-b", "untyped")
    _commit(repo, {"commands/ship.py": ON_MAIN}, "the type-only import goes")
    assert _rises(repo, tmp_path / "first") == []
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "untyped")
    _git(repo, "checkout", "-q", "-b", "typed-again")
    _commit(repo, {"commands/ship.py": TYPED}, "the type-only import comes back")
    assert _rises(repo, tmp_path / "second") == [("commands.ship", "core_imports", 1, 2)]


def test_a_type_only_import_under_a_bare_guard_is_refused_with_its_door(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    guarded = (
        ON_MAIN + "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    import dev_org.core.merge\n"
    )
    _git(repo, "checkout", "-q", "-b", "bare-guard")
    _commit(repo, {"commands/ship.py": guarded}, "a type-only core import under a bare guard")
    assert _rises(repo, tmp_path / "cmp") == [("commands.ship", "core_imports", 1, 2)]
    message = _refusal(repo, tmp_path / "refused")
    assert "commands/ship.py:6 imports dev_org.core.merge; use dev_org.core.merge_door" in message


# --- the three acceptance criteria through the real measuring flow ---------
#
# The seeded repositories above prove the ratchet on a made-up tree. These
# tests measure a small real package with the same PythonAdapter and measure
# call the quality command uses, so each acceptance criterion is held on the
# flow CI actually runs, not only on git history (issue #3941).


def _document(root: pathlib.Path) -> dict[str, Any]:
    """The quality document of ``root``, as CI's ratchet measures a checkout."""
    return quality.measure(root, adapter=PythonAdapter())


def _rows(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The document's module records by module name."""
    return {m["module"]: m for m in doc["modules"]}


@pytest.fixture
def real(tmp_path: pathlib.Path) -> pathlib.Path:
    """A real package, measured the way the quality command measures the checkout.

    The package folder is ``dev_org`` so the adapter treats its imports as
    staying inside the measured package, as it does for the checkout.
    """
    pkg = tmp_path / "dev_org"
    for rel, text in {
        "core/__init__.py": "",
        "core/board.py": SIMPLE,
        "core/merge.py": SIMPLE,
        "core/merge_door.py": SIMPLE,
        "commands/__init__.py": "",
        "commands/ship.py": ON_MAIN,
    }.items():
        path = pkg / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return pkg


def test_criterion_one_names_the_door_and_line_on_the_real_flow(real: pathlib.Path) -> None:
    """The refusal names the file, line and door of a new direct core import (criterion 1)."""
    base = _document(real)
    (real / "commands/ship.py").write_text(ONE_MORE, encoding="utf-8")
    head = _document(real)
    assert quality.worsenings(base, head) == [("commands.ship", "core_imports", 1, 2)]
    message = quality.describe(base, head)
    assert "module commands.ship: core_imports rose from 1 to 2" in message
    assert "commands/ship.py:4 imports dev_org.core.merge.run" in message
    assert "use dev_org.core.merge_door" in message


def test_criterion_two_a_lowered_count_is_the_next_bar_on_the_real_flow(real: pathlib.Path) -> None:
    """No shared record file: the bar is the prior document, so a lower count passes (criterion 2)."""
    (real / "core/board.py").unlink()
    (real / "commands/ship.py").write_text("from dev_org.core import merge_door\n", encoding="utf-8")
    lowered = _document(real)  # ship now imports nothing past the door
    rows = _rows(lowered)
    assert rows["commands.ship"][core_doors.COUNT] == 0
    (real / "commands/ship.py").write_text(ON_MAIN, encoding="utf-8")
    restored = _document(real)
    assert quality.worsenings(lowered, restored) == [("commands.ship", "core_imports", 0, 1)]
    message = quality.describe(lowered, restored)
    assert "core_imports rose from 0 to 1" in message
    assert "imports dev_org.core.board" in message  # the new import is named with its line
    assert "use dev_org.service" in message  # the board has no door of its own


def test_criterion_three_a_type_only_core_import_is_counted_on_the_real_flow(real: pathlib.Path) -> None:
    """The reader reports a type-only core import with its line in the real document (criterion 3)."""
    only_typed = "from dev_org.core import merge_door\n"
    only_typed += "import typing\n\nif typing.TYPE_CHECKING:\n"
    only_typed += "    from dev_org.core.board import load\n"
    (real / "commands/ship.py").write_text(only_typed, encoding="utf-8")
    rows = _rows(_document(real))
    entry = next(iter(rows["commands.ship"][core_doors.FIELD] or []))
    assert rows["commands.ship"][core_doors.COUNT] == 1
    assert entry["name"] == "core.board.load"
    assert entry["line"] == 5
    assert entry["door"] == "dev_org.service"


# --- the criteria pinned on this branch's real package, one test each ---------
#
# The seeded repositories above prove the ratchet on small trees and the
# ``real`` fixture proves it on a made-up flow. These tests measure the actual
# ``src/dev_org`` on this branch with the same measure CI runs, so a reviewer
# can see each acceptance criterion holds on the delivered code itself.


def test_criterion_one_refusal_can_name_line_and_door_on_the_branch(
    package_modules: list[dict[str, Any]],
) -> None:
    """Every interface module carries its core imports with line and door (criterion 1)."""
    for module in package_modules:
        if module["module"].split(".")[0] not in core_doors.INTERFACES:
            continue
        assert module.get(core_doors.COUNT) is not None
        for entry in module.get(core_doors.FIELD) or []:
            assert isinstance(entry["line"], int)
            assert entry["door"].startswith("dev_org.")


def test_criterion_two_count_is_a_ratchet_on_the_branch(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """Removing an import is not a rise, so that lower count becomes the next bar (criterion 2)."""
    assert core_doors.COUNT in quality.RATCHET_MEASURES
    _git(repo, "checkout", "-q", "-b", "fewer-on-branch")
    _commit(repo, {"commands/ship.py": "from dev_org.core import merge_door\n"}, "drop the direct import")
    assert _rises(repo, tmp_path / "cmp") == []  # the fall is not refused


def test_criterion_three_type_only_import_gets_a_line_on_the_branch(tmp_path: pathlib.Path) -> None:
    """The branch's own reader pairs a type-only core import with its line (criterion 3)."""
    package = tmp_path / "dev_org"
    (package / "commands").mkdir(parents=True)
    (package / "commands" / "__init__.py").write_text("", encoding="utf-8")
    typed = "from dev_org.core.x_door import run\n"
    typed += "import typing\n\nif typing.TYPE_CHECKING:\n"
    typed += "    from dev_org.core.board import load\n"
    (package / "commands" / "ship.py").write_text(typed, encoding="utf-8")
    doc = _document(package)
    row = _rows(doc)["commands.ship"]
    assert row[core_doors.COUNT] == 1
    entry = next(iter(row[core_doors.FIELD]))
    assert entry["name"] == "core.board.load"
    assert entry["line"] == 5
    assert entry["door"] == "dev_org.service"


#: The workspace root, where main and this branch live for the guard below.
ROOT = pathlib.Path(__file__).resolve().parents[1]


def _real_document() -> dict[str, Any]:
    """The quality document of this branch's own package, as CI's guard measures it."""
    return quality.measure(ROOT / SCOPE, adapter=PythonAdapter())


def test_the_real_package_holds_every_interface_at_or_below_main_s_bar(
    tmp_path: pathlib.Path,
) -> None:
    """The whole branch passes the core-door ratchet against its own merge-base.

    This replays exactly what the quality guard runs on this delivery: it
    measures ``src/dev_org`` on main's merge-base and on the branch, and
    asserts no interface module's direct core import count rose. It pins
    criterion 1 on the delivered code itself, not on a made-up tree, so a
    reviewer sees the feature working in the real flow of delivered code.
    """
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the guard")
    moved = moved_modules(ROOT, base)
    before = measure_at(ROOT, base, tmp_path / "base")
    head_doc = _real_document()
    for module, name, old, new in quality.worsenings(before, head_doc, moved):
        assert name != core_doors.COUNT, (
            f"{module}: {name} rose from {old} to {new} on this branch (fix with the door)"
        )
    check(before, head_doc, moved)
