"""The core's machine door answers from the machine the caller hands it (issue #3520)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.run.machines import machine_door
from dev_org.core.run.machines.machine_door import Answer, EngineFact

DOOR = pathlib.Path(machine_door.__file__)


class StubMachine:
    """A machine with the programs and probe answers a test names."""

    def __init__(self, programs: dict[str, str], answers: dict[str, Answer | None]) -> None:
        self.programs = programs
        self.answers = answers
        self.asked: list[list[str]] = []

    def find(self, program: str) -> str | None:
        return self.programs.get(program)

    def ask(self, args: list[str]) -> Answer | None:
        self.asked.append(args)
        return self.answers.get(args[0])


def test_the_door_reads_the_engine_version_from_the_machine_it_is_given() -> None:
    machine = StubMachine({"opencode": "/bin/opencode"}, {"/bin/opencode": Answer(0, "1.2.3\nmore\n")})

    assert machine_door.engine(machine) == EngineFact(installed=True, version="1.2.3")
    assert machine.asked == [["/bin/opencode", "--version"]]


def test_the_door_says_a_missing_engine_is_not_installed_and_asks_nothing() -> None:
    machine = StubMachine({}, {})

    assert machine_door.engine(machine) == EngineFact(installed=False)
    assert machine.asked == []


def test_an_engine_that_names_no_version_is_installed_without_one() -> None:
    for answer in (None, Answer(1, "1.2.3"), Answer(0, "  ")):
        machine = StubMachine({"opencode": "/bin/opencode"}, {"/bin/opencode": answer})
        assert machine_door.engine(machine) == EngineFact(installed=True)


def test_the_door_imports_no_adapter() -> None:
    tree = ast.parse(DOOR.read_text())
    names = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    names += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    adapters = (
        "dev_org.adapters.agents",
        "dev_org.adapters.gateway",
        "dev_org.adapters.machines.runtime",
        "dev_org.adapters.machines.providers",
    )
    assert not [name for name in names if name.startswith(adapters)]
