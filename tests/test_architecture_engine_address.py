"""Outside the agents package, nothing reads the engine contract's old address.

The core defines the engine contract in ``dev_org.model.contracts.adapter_contracts``
(ADR-DEV-043). ``dev_org.adapters.agents.protocol`` only re-exports it for the adapters
and their tests, so a composition root that still reads it would keep the old
address alive (issue #3489).
"""

from __future__ import annotations

import pathlib
import re

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
AGENTS = SRC / "adapters" / "agents"
OLD_ADDRESS = re.compile(
    r"^\s*(?:from dev_org\.adapters\.agents\.protocol import"
    r"|from dev_org\.adapters\.agents import protocol\b"
    r"|import dev_org\.adapters\.agents\.protocol\b)",
    re.MULTILINE,
)


def _source_files() -> list[pathlib.Path]:
    """Every Python file of the source tree, leaving out the tests that sit in module folders."""
    return [path for path in SRC.rglob("*.py") if "tests" not in path.relative_to(SRC).parts]


def _moved_test(name: str) -> pathlib.Path:
    """The place of a test file in its module's own tests folder."""
    (path,) = (
        p for p in (*SRC.rglob(name), *(SRC.parents[1] / "tests").glob(name)) if p.parent.name == "tests"
    )
    return path


def _readers_of_the_old_address() -> list[str]:
    """Every source file outside the agents package that imports the old address."""
    outside = (path for path in _source_files() if AGENTS not in path.parents)
    return sorted(str(path.relative_to(SRC)) for path in outside if OLD_ADDRESS.search(path.read_text()))


def test_only_the_agents_package_reads_the_old_engine_contract_address():
    """The composition roots take the engine names from the core, not from agents."""
    assert _readers_of_the_old_address() == []


def _adapters_reading_the_old_address() -> list[str]:
    """Every file in the agents package, but the re-export, that imports the old address."""
    inside = (path for path in _source_files() if AGENTS in path.parents and path != AGENTS / "protocol.py")
    return sorted(str(path.relative_to(SRC)) for path in inside if OLD_ADDRESS.search(path.read_text()))


def test_no_engine_adapter_reads_the_old_engine_address():
    """The adapters take the engine names from the core, so the re-export can go (issue #3755)."""
    assert _adapters_reading_the_old_address() == []


#: The tests of the scripted, sandbox and remote engines, and of engine errors and marks (issue #3784).
MOVED_ENGINE_TESTS = (
    "test_engine_attempt_mark.py",
    "test_engine_error.py",
    "test_engine_independence.py",
    "test_scripted_engine.py",
    "test_scripted_engine_error.py",
    "test_scripted_solutions.py",
    "test_sandbox_engine.py",
    "test_attempts_remote_engine.py",
)


def test_the_engine_tests_read_the_contract_from_the_core() -> None:
    """These tests take the engine names from the core, so the re-export can go (issue #3784)."""
    readers = [name for name in MOVED_ENGINE_TESTS if OLD_ADDRESS.search(_moved_test(name).read_text())]
    assert readers == []


CORE_ADDRESS = re.compile(
    r"^from dev_org\.model\.contracts\.adapter_contracts\.(?:engine|language) import", re.MULTILINE
)


def test_each_engine_test_takes_its_contract_names_from_the_core() -> None:
    """Each moved test still imports the names, now from the core address (issue #3784)."""
    missing = [name for name in MOVED_ENGINE_TESTS if not CORE_ADDRESS.search(_moved_test(name).read_text())]
    assert missing == []


def test_the_guard_recognizes_each_form_of_the_old_import():
    """Pin the pattern so a loosening cannot silently let a reader through."""
    for line in (
        "from dev_org.adapters.agents.protocol import EngineError",
        "    from dev_org.adapters.agents.protocol import OWNER_ENV",
        "from dev_org.adapters.agents import protocol",
        "import dev_org.adapters.agents.protocol",
    ):
        assert OLD_ADDRESS.search(line), line
    assert not OLD_ADDRESS.search("from dev_org.model.contracts.adapter_contracts.engine import EngineError")
