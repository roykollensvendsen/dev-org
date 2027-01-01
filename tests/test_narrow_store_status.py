"""The status, health and doctor commands read only the records they use (issue #3180).

Epic #2917 moves each part of dev-org off ``Store``, the contract for every kind
of stored record. The show command has its own pin; this one holds the
overview, the health view and the doctor to the same rule.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.entries.commands.doctor import checks
from dev_org.entries.commands.status import gather, health_gather
from dev_org.foundation.state.store import Store
from dev_org.foundation.state.tests.test_architecture_store import new_holders
from dev_org.service.delivery.attempts import settle

_READS = {"all_tasks", "attempts_for_task", "events_for_task", "events_for_attempt"}


def _names_store(source: str) -> bool:
    """Whether a source imports, annotates or reaches the whole ``Store``."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and any(alias.name == "Store" for alias in node.names):
            return True
        if "Store" in (getattr(node, "id", None), getattr(node, "attr", None)):
            return True
    return False


def _operations(protocol: type) -> set[str]:
    """The public operations a protocol declares itself, without its bases."""
    return {name for name in vars(protocol) if not name.startswith("_")}


def test_status_health_and_doctor_do_not_name_the_whole_store() -> None:
    assert _names_store("def run(kept: store.Store) -> None: ...\n")
    for module in (gather, health_gather, checks):
        source = pathlib.Path(str(module.__file__)).read_text(encoding="utf-8")
        assert not _names_store(source), f"{module.__name__} names the whole Store"


def test_no_file_of_the_status_commands_names_the_whole_store() -> None:
    """Every file under the status commands, a new one included, takes small contracts only (issue #3424)."""
    folder = pathlib.Path(str(gather.__file__)).parent
    files = sorted(folder.glob("*.py"))
    assert {"gather.py", "health_gather.py", "show_gather.py"} <= {path.name for path in files}
    named = [path.name for path in files if _names_store(path.read_text(encoding="utf-8"))]
    assert named == []


def test_the_overview_asks_only_for_its_reads_and_the_settling_writes() -> None:
    assert set(gather.StatusRecords.__mro__) & {Store} == set()
    assert settle.SettlingRecords in gather.StatusRecords.__mro__
    assert _operations(gather.StatusRecords) == _READS


#: The gather files of status, health and show that issue #4398 names.
_GATHER_FILES = ("gather.py", "health_gather.py", "show_gather.py")
#: A type-only import of the whole contract, which the quality measure counts too.
_TYPED_WHOLE_STORE = "\nif TYPE_CHECKING:\n    from dev_org.foundation.state.store import Store\n"


def test_the_quality_measure_refuses_a_whole_store_in_each_gather_file(tmp_path: pathlib.Path) -> None:
    """The three gather files pass the measure CI uses, and each fails it with a type-only ``Store``."""
    folder = pathlib.Path(str(gather.__file__)).parent
    copied = tmp_path / "dev_org" / "commands" / "status"
    copied.mkdir(parents=True)
    for name in _GATHER_FILES:
        (copied / name).write_text((folder / name).read_text(encoding="utf-8"), encoding="utf-8")
    assert new_holders(tmp_path / "dev_org", allowed=()) == []

    for name in _GATHER_FILES:
        path = copied / name
        path.write_text(path.read_text(encoding="utf-8") + _TYPED_WHOLE_STORE, encoding="utf-8")
    refused = new_holders(tmp_path / "dev_org", allowed=())
    assert [line.split(":")[0] for line in refused] == sorted(
        f"commands/status/{name}" for name in _GATHER_FILES
    )
