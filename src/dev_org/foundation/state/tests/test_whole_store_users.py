"""The files that take the whole ``Store`` are named against a recorded list (issue #4928).

Epic #2917 moves every part of dev-org from ``Store``, the contract for every
kind of stored record, to small contracts for only the records it uses. The
quality ratchet only counts the files that still take the whole contract, so
one file narrowed and another added would pass unseen. This check compares
each file with ``whole_store_users.txt``: a new user is refused with its path
and line, and a file that no longer takes it is asked to leave the list.

What counts as taking ``Store`` is decided in one place, the store guard in
``test_architecture_store_contracts``; this file reuses it.
"""

from __future__ import annotations

import pathlib

from dev_org.foundation.state.tests.test_architecture_store_contracts import SRC, _holders

LIST = pathlib.Path(__file__).parent / "whole_store_users.txt"


def _recorded(text: str) -> set[str]:
    """The paths on the list, without its comments and blank lines."""
    lines = (line.strip() for line in text.splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def _problems(src: pathlib.Path, recorded: set[str]) -> list[str]:
    """One message for each unlisted user of ``Store``, and for each listed file that left it."""
    holders = _holders(src)
    new = [_unlisted(name, line) for name, line in holders.items() if name not in recorded]
    gone = [_left(name) for name in sorted(recorded - holders.keys())]
    return new + gone


def _unlisted(name: str, line: int) -> str:
    """What the author of a new user of ``Store`` is told."""
    return (
        f"{name}:{line} takes the whole Store but is not on {LIST.name}; "
        "take the small contracts for only the records it uses instead"
    )


def _left(name: str) -> str:
    """What the author of a narrowed file is told."""
    return f"{name} no longer takes the whole Store; remove its line from {LIST.name}"


def _write(src: pathlib.Path, name: str, source: str) -> None:
    """Put one made-up source file in a made-up tree."""
    path = src / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)


def test_a_new_whole_store_user_is_refused_by_name(tmp_path: pathlib.Path) -> None:
    _write(tmp_path, "core/listed.py", "from dev_org.state.store import Store\n")
    _write(tmp_path, "core/new.py", '"""New."""\n\nfrom dev_org.state import Store\n')
    annotated = "from dev_org.state import store\n\ndef run(s: store.Store) -> None: ...\n"
    _write(tmp_path, "core/annotated.py", annotated)
    _write(tmp_path, "core/narrow.py", "from dev_org.state.store import TaskStore\n")

    problems = _problems(tmp_path, {"core/listed.py"})

    assert problems == [_unlisted("core/annotated.py", 3), _unlisted("core/new.py", 3)]
    assert problems[1].startswith("core/new.py:3 takes the whole Store but is not on whole_store_users.txt")


def test_a_narrowed_module_is_asked_to_leave_the_list(tmp_path: pathlib.Path) -> None:
    _write(tmp_path, "core/narrowed.py", "from dev_org.state.store import EventStore, TaskStore\n")

    problems = _problems(tmp_path, {"core/narrowed.py"})

    (problem,) = problems
    assert problem.startswith("core/narrowed.py no longer takes the whole Store")
    assert problem.endswith("remove its line from whole_store_users.txt")


def test_a_type_checking_import_of_store_counts(tmp_path: pathlib.Path) -> None:
    source = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from dev_org.state import Store\n"
    _write(tmp_path, "core/typed.py", source)

    (problem,) = _problems(tmp_path, set())

    assert problem.startswith("core/typed.py:4 takes the whole Store but is not on")


def test_the_list_skips_comments_and_blank_lines() -> None:
    assert _recorded("# a comment\n\n  core/a.py  \n") == {"core/a.py"}


def test_the_source_tree_matches_the_recorded_list() -> None:
    problems = _problems(SRC, _recorded(LIST.read_text(encoding="utf-8")))
    assert not problems, "; ".join(problems)
