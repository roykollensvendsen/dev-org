"""The count of files taking the whole record store only goes down (issue #3247, issue #3296, epic #2917).

The quality measure lists, in the ``whole_store`` field of the system record
(issue #3095), every file outside the store and the files that join dev-org's
parts together that takes ``Store``, the contract for every kind of record.
This guard reads that same measure: a file the measure finds that is not on
``ALLOWED`` is refused with its file and line, and an entry on ``ALLOWED``
that no longer takes the whole store is refused too, so the list only shrinks.
``tests/test_architecture.py`` runs both checks against the real source tree.

Today the measure finds no holder at all, so ``ALLOWED`` is empty; the stricter
guard in ``src/dev_org/foundation/state/tests/test_architecture_store_contracts.py`` keeps it so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history
from dev_org.foundation.state.tests.test_architecture_store_contracts import (
    SRC,
    _line_taking_the_whole_store,
    _small_contracts,
)

if TYPE_CHECKING:
    import pathlib

__all__ = ["ALLOWED", "SRC", "new_holders", "stale_entries"]

#: The files still allowed to take the whole ``Store``, as the measure found them.
#: Each slice that narrows one of them removes its row in the same pull request.
ALLOWED: tuple[str, ...] = ()


def _measured(src: pathlib.Path) -> list[str]:
    """The holders the quality measure finds in a source tree, read as the real measure reads it."""
    adapter = PythonAdapter()
    found = history.whole_store([adapter.read(src, path) for path in adapter.files(src)])
    assert found is not None, "the language adapter could not tell a file's imports"
    return found


def new_holders(src: pathlib.Path, allowed: tuple[str, ...]) -> list[str]:
    """One refusal for each holder the measure finds that is not on the allowed list."""
    refused = [name for name in _measured(src) if name not in allowed]
    return [_refusal(src, name) for name in refused]


def _refusal(src: pathlib.Path, name: str) -> str:
    line = _line_taking_the_whole_store((src / name).read_text(encoding="utf-8"))
    return (
        f"{name}:{line} takes the whole Store and is not on the allowed list; "
        f"take the small contracts for only the records it uses instead ({_small_contracts()})"
    )


def stale_entries(src: pathlib.Path, allowed: tuple[str, ...]) -> list[str]:
    """The allowed entries the measure no longer finds, which must leave the list."""
    found = set(_measured(src))
    return [name for name in allowed if name not in found]


def _write(src: pathlib.Path, name: str, source: str) -> None:
    path = src / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def test_a_new_whole_store_holder_is_refused(tmp_path: pathlib.Path) -> None:
    tmp_path = tmp_path / "dev_org"
    _write(tmp_path, "core/new.py", '"""New."""\n\nfrom dev_org.foundation.state.store import Store\n')
    _write(tmp_path, "core/old.py", "from dev_org.foundation.state import Store\n")
    _write(tmp_path, "core/narrow.py", "from dev_org.foundation.state.store import TaskStore\n")
    # The store's own folder and the files that join the parts are not counted.
    _write(tmp_path, "foundation/state/inner.py", "from dev_org.foundation.state.store import Store\n")
    _write(tmp_path, "service/loop/service.py", "from dev_org.foundation.state.store import Store\n")

    (refusal,) = new_holders(tmp_path, allowed=("core/old.py",))
    assert refusal.startswith("core/new.py:3 takes the whole Store")
    for contract in ("TaskStore", "AttemptStore", "EventStore"):
        assert contract in refusal


def test_a_made_up_module_taking_only_small_contracts_is_accepted(tmp_path: pathlib.Path) -> None:
    tmp_path = tmp_path / "dev_org"
    source = "from dev_org.foundation.state.store import AttemptStore, EventStore, TaskStore\n"
    _write(tmp_path, "core/made_up.py", source)

    assert new_holders(tmp_path, allowed=()) == []
    _write(tmp_path, "core/made_up.py", source + "from dev_org.foundation.state.store import Store\n")
    (refusal,) = new_holders(tmp_path, allowed=())
    assert refusal.startswith("core/made_up.py:2 takes the whole Store and is not on the allowed list")


def test_the_allowed_list_names_only_real_holders(tmp_path: pathlib.Path) -> None:
    tmp_path = tmp_path / "dev_org"
    _write(tmp_path, "core/held.py", "from dev_org.foundation.state import Store\n")
    _write(tmp_path, "core/narrowed.py", "from dev_org.foundation.state.store import TaskStore\n")

    assert stale_entries(tmp_path, ("core/held.py", "core/narrowed.py")) == ["core/narrowed.py"]
    assert list(ALLOWED) == sorted(ALLOWED)


def test_a_type_checking_import_counts_as_a_holder(tmp_path: pathlib.Path) -> None:
    tmp_path = tmp_path / "dev_org"
    source = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from dev_org.foundation.state.store import Store\n"
    _write(tmp_path, "core/typed.py", source)

    assert _measured(tmp_path) == ["core/typed.py"]
    (refusal,) = new_holders(tmp_path, allowed=())
    assert refusal.startswith("core/typed.py:4 takes the whole Store")
