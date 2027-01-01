"""The status and health commands read the board through the core's status door (issue #3519)."""

from __future__ import annotations

import ast
import importlib.util
import pathlib

import pytest

from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.board.issues import ready_faults, status_door
from dev_org.entries.commands.status import gather, health_gather
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

SRC = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org"
ADAPTERS = (
    "dev_org.adapters.gateway",
    "dev_org.adapters.agents",
    "dev_org.adapters.machines.providers",
    "dev_org.adapters.machines.runtime",
)


def _submodules(node: ast.ImportFrom) -> list[str]:
    """The modules a ``from package import x`` names, wherever the layer folders nest them (ADR-DEV-047)."""
    found = []
    for alias in node.names:
        name = f"{node.module}.{alias.name}"
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError:
            spec = None
        if spec is not None:
            found.append(name)
    return found


def _imports(path: pathlib.Path) -> list[str]:
    """Every absolute module name the file imports, also inside functions."""
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def _reaches_an_adapter(path: pathlib.Path) -> list[str]:
    return [name for name in _imports(path) if name.startswith(ADAPTERS)]


def test_the_door_hands_back_what_the_chosen_reader_reads() -> None:
    """The door calls the reader the caller chose, with the repository it was given."""
    asked: list[str] = []
    issue = BoardIssue(external_id="7", title="seven")

    def reader(repo: str) -> list[BoardIssue]:
        asked.append(repo)
        return [issue]

    assert status_door.open_issues(reader, "owner/name") == [issue]
    assert asked == ["owner/name"]


def test_a_reader_that_cannot_read_the_board_raises_through_the_door() -> None:
    """The failure stays the caller's to name, so the door lets it through."""

    def down(_repo: str) -> list[BoardIssue]:
        msg = "the board cannot be reached"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="cannot be reached"):
        status_door.open_issues(down, "owner/name")


def test_the_door_imports_no_adapter() -> None:
    """The core knows only the reader's contract (ADR-DEV-012)."""
    assert _reaches_an_adapter(SRC / "core" / "board" / "issues" / "status_door.py") == []


def test_the_status_and_health_gatherers_import_no_gateway_module() -> None:
    """Neither gatherer reaches the gateway, also not inside a function."""
    for name in ("gather.py", "health_gather.py"):
        assert _reaches_an_adapter(SRC / "entries" / "commands" / "status" / name) == [], name


def _core_reads_past_the_door(path: pathlib.Path) -> list[str]:
    """Every part of the core the file imports other than the status door."""
    reached: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        reached.extend(_modules_named(node))
    return [
        name
        for name in reached
        if name.startswith("dev_org.core.") and name != "dev_org.core.board.issues.status_door"
    ]


def _modules_named(node: ast.AST) -> list[str]:
    """The modules one import names; ``from dev_org.core import x`` names ``dev_org.core.x``."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom) or not node.module:
        return []
    return _submodules(node) or [node.module]


def test_the_status_and_health_gatherers_read_the_core_only_through_the_door() -> None:
    """Neither gatherer imports a core module other than the status door (issue #4038)."""
    for name in ("gather.py", "health_gather.py"):
        assert _core_reads_past_the_door(SRC / "entries" / "commands" / "status" / name) == [], name


def test_the_door_check_names_a_core_module_imported_past_it(tmp_path: pathlib.Path) -> None:
    """The check catches each import form that reaches past the door."""
    source = tmp_path / "gatherer.py"
    source.write_text(
        "from dev_org.core.board.issues import show, status_door\n"
        "import dev_org.core.board.issues.work_view\n"
        "from dev_org.core.observe.flow.flow import rate\n"
        "from dev_org.core.board.issues.status_door import BoardIssue\n",
        encoding="utf-8",
    )
    assert sorted(_core_reads_past_the_door(source)) == [
        "dev_org.core.board.issues.show",
        "dev_org.core.board.issues.work_view",
        "dev_org.core.observe.flow.flow.rate",
    ]


def test_the_door_hands_dependency_numbers_and_bodies_to_the_chosen_readers() -> None:
    """The ready check's two reads pass through the door unchanged (issue #3531)."""
    asked: list[object] = []

    def states(repo: str, numbers: object) -> dict[str, str]:
        asked.append((repo, numbers))
        return {"9": "completed"}

    def experts(repo: str, body: str) -> dict[str, int]:
        asked.append((repo, body))
        return {"a/AGENTS.md": 12}

    assert status_door.closed_states(states, "o/n", frozenset({"9"})) == {"9": "completed"}
    assert status_door.closed_states(states, "o/n", frozenset()) == {}
    assert status_door.expert_lines(experts, "o/n", "body") == {"a/AGENTS.md": 12}
    assert asked == [("o/n", frozenset({"9"})), ("o/n", "body")]


def test_the_ready_check_imports_no_gateway_module() -> None:
    """The ready check reaches its reads only through the door (issue #3531)."""
    assert _reaches_an_adapter(SRC / "entries" / "commands" / "ready_check.py") == []


def test_both_gatherers_read_a_local_board_through_the_wiring_reader(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The real flow: the board wiring chooses the reader and the door reads a local board with it."""
    board = LocalBoard(str(tmp_path))
    board.save_issue(
        "41",
        {"external_id": "41", "internal_id": "41", "title": "a slice", "state": "Open", "labels": ["ready"]},
    )
    called: list[str] = []
    real = board_wiring.fetch_open_issues

    def spy(repo: str) -> list[BoardIssue]:
        called.append(repo)
        return real(repo)

    monkeypatch.setattr(board_wiring, "fetch_open_issues", spy)
    repo = f"local:{tmp_path}"
    for module in (gather, health_gather):
        issues = vars(module)["_board"](repo)
        assert [(i.external_id, i.title) for i in issues] == [("41", "a slice")]
    assert called == [repo, repo]


def test_the_door_names_a_ready_issue_whose_text_has_a_fault() -> None:
    """The door hands on the core's finding: a ready issue with an empty body has a fault (issue #5701)."""
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    issues = [BoardIssue(external_id="8", title="eight", labels=labels)]
    found = status_door.ready_faults(issues)
    assert [finding.number for finding in found] == ["8"]
    assert found == ready_faults.ready_faults(issues)
