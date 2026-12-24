"""The loop wiring takes only the record contracts it uses (issue #3847, epic #2917).

The loop wiring builds the board loop's steps around the real adapters. It
once fell back on the in-memory store, which carries every kind of record,
when no durable store was reachable. These tests pin that no file of the
folder names the whole store, or a store that carries all of it, so each part
keeps to the small contract it uses.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from tests.test_architecture_store import new_holders
from tests.test_architecture_store_contracts import SRC

from dev_org.loop_wiring import merge_pass
from dev_org.reconcilers import LockRecords, NoLockRecords

if TYPE_CHECKING:
    import pathlib

FOLDER = SRC / "loop_wiring"
#: The contract for every kind of record, and the two stores that keep them all.
WHOLE_STORE = re.compile(r"\b(?:Store|InMemoryStore|PostgresStore)\b")


def whole_store_names(folder: pathlib.Path) -> list[str]:
    """Each file in the folder that names the whole store, with the first line that does."""
    found = []
    for path in sorted(folder.rglob("*.py")):
        lines = path.read_text(encoding="utf-8").splitlines()
        hits = [number for number, line in enumerate(lines, start=1) if WHOLE_STORE.search(line)]
        if hits:
            found.append(f"{path.relative_to(folder).as_posix()}:{hits[0]}")
    return found


def test_no_loop_wiring_file_names_the_whole_store() -> None:
    assert (FOLDER / "merge_pass.py").is_file()
    assert whole_store_names(FOLDER) == []


def test_the_measure_counts_no_loop_wiring_file() -> None:
    refused = [line for line in new_holders(SRC, allowed=()) if line.startswith("loop_wiring/")]
    assert refused == []


def test_the_measure_refuses_a_new_whole_store_in_the_folder(tmp_path: pathlib.Path) -> None:
    folder = tmp_path / "dev_org" / "loop_wiring"
    folder.mkdir(parents=True)
    source = '"""Wide."""\n\nfrom dev_org.state.store import Store\n'
    (folder / "wide.py").write_text(source, encoding="utf-8")
    (refusal,) = new_holders(tmp_path / "dev_org", allowed=())
    assert refusal.startswith("loop_wiring/wide.py:3 takes the whole Store")


def test_a_new_whole_store_in_the_folder_is_found(tmp_path: pathlib.Path) -> None:
    (tmp_path / "narrow.py").write_text("from dev_org.state.store import TaskStore\n", encoding="utf-8")
    (tmp_path / "wide.py").write_text(
        '"""Wide."""\n\nfrom dev_org.state.store import InMemoryStore\n', encoding="utf-8"
    )
    assert whole_store_names(tmp_path) == ["wide.py:3"]


def test_the_empty_lock_records_offer_the_whole_lock_contract() -> None:
    records: LockRecords = NoLockRecords()
    contract = {name for name in vars(LockRecords) if not name.startswith("_")}
    assert contract <= set(vars(NoLockRecords))
    assert records.all_tasks() == []
    assert records.attempts_for_task("t-1") == []
    assert records.get_reservation("a-1") is None
    records.discard_reservation("a-1")


def test_an_unreachable_store_clears_no_lock() -> None:
    (locks, *_) = merge_pass.compose_reconcilers(".", None)
    assert locks.kind == "expired_lock"
    assert locks.list_leftover() == []
