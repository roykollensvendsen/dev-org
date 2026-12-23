"""The status, health and doctor commands read only the records they use (issue #3180).

Epic #2917 moves each part of dev-org off ``Store``, the contract for every kind
of stored record. The show command has its own pin; this one holds the
overview, the health view and the doctor to the same rule.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.attempts import settle
from dev_org.commands.doctor import checks
from dev_org.commands.status import gather, health_gather
from dev_org.state.store import Store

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
