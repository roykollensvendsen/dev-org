"""The entry service takes its GitHub adapter from the board wiring (issue #3920, epic #3322).

Choosing which adapter runs is the caller's job (ADR-DEV-012): the board
wiring builds the delivery's board, gateway, fallback journal and clock, and
the service only hands them on.
"""

from __future__ import annotations

import ast
import pathlib
import re
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery import make_policy
from dev_org.model.contracts.adapter_contracts import gateway as gateway_contract
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pytest

SERVICE = pathlib.Path(service.__file__)


def gateway_import_lines(source: str, name: str) -> list[str]:
    """Every import in ``source`` of the gateway layer, as ``name:line: module``."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        modules = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
        if isinstance(node, ast.ImportFrom) and node.module:
            modules = [f"{node.module}.{alias.name}" for alias in node.names]
        found.extend(f"{name}:{node.lineno}: {module}" for module in modules if _is_gateway(module))
    return found


def _is_gateway(module: str) -> bool:
    return module.split(".")[:3] == ["dev_org", "adapters", "gateway"]


def test_the_service_imports_no_gateway_module() -> None:
    """The service names no gateway module, and no gateway class is left on it."""
    assert gateway_import_lines(SERVICE.read_text(encoding="utf-8"), SERVICE.name) == []
    for name in ("GitHubAdapter", "GatewayService", "OperationJournal", "Clock", "_dependency_reads"):
        assert not hasattr(service, name), f"service still carries {name}"


def test_the_service_names_no_gateway_module_even_as_a_string() -> None:
    """A gateway module loaded by name, past the import finder, is refused too."""
    text = SERVICE.read_text(encoding="utf-8")
    named = [n for n, line in enumerate(text.splitlines(), 1) if "dev_org.adapters.gateway" in line]
    assert named == [], f"service.py names a gateway module on lines {named}"


def test_the_import_finder_names_the_line_of_a_gateway_import() -> None:
    """A gateway import is reported with its line, so the failure points at it."""
    source = "import os\nfrom dev_org.adapters.gateway.github import GitHubAdapter\nfrom dev_org.adapters import gateway\n"
    assert gateway_import_lines(source, "service.py") == [
        "service.py:2: dev_org.adapters.gateway.github.GitHubAdapter",
        "service.py:3: dev_org.adapters.gateway",
    ]


def test_the_delivery_board_is_built_by_the_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    """The delivery run's board seam on the service is the wiring's, which reads its adapter at call time."""
    made: list[dict[str, object]] = []
    monkeypatch.setattr(board_wiring, "GitHubAdapter", lambda **keys: made.append(keys) or "board")
    monkeypatch.setattr(settings, "read_key", lambda _name: "42")
    assert delivery_wiring.delivery_board("owner/repo") == "board"
    assert made == [{"app_id": 42, "private_key_path": settings.PEM_FILE, "repo": "owner/repo"}]
    assert delivery_wiring.delivery_gateway is board_wiring.GatewayService


def test_the_service_re_exposes_only_the_wiring_s_own_seams() -> None:
    """The service's delivery seams are the wiring's own objects, not copies it builds itself (issue #3920).

    Taking the adapter "from the wiring" is only true while the service binds
    the wiring's seam functions and class directly: a local re-declaration
    would silently rebuild an adapter and break the core's contract-only view.
    """
    assert delivery_wiring.delivery_board is board_wiring.delivery_board
    assert delivery_wiring.delivery_gateway is board_wiring.delivery_gateway
    assert delivery_wiring.delivery_gateway is board_wiring.GatewayService
    assert not hasattr(service, "_dependency_reads")


#: A test that swaps a gateway class on the service, which no longer carries one.
_SERVICE_PATCH = re.compile(
    r"setattr\(\s*service\s*,\s*\"(GitHubAdapter|GatewayService|OperationJournal|Clock)\""
)


def test_no_test_patches_a_gateway_class_on_the_service() -> None:
    """Tests that swapped the service's GitHub adapter now swap the board wiring's (issue #3920)."""
    tests = pathlib.Path(__file__).parent
    offenders = [
        path.name
        for path in sorted(tests.glob("test_*.py"))
        if _SERVICE_PATCH.search(path.read_text("utf-8"))
    ]
    assert offenders == [], "patch board_wiring, not service, in: " + ", ".join(offenders)


_GATEWAY_NAMES = frozenset(
    {"GitHubAdapter", "GatewayService", "OperationJournal", "Clock", "_dependency_reads"}
)


def service_gateway_reads(source: str, name: str) -> list[str]:
    """Every ``service.<gateway class>`` read in ``source``, as ``name:line: attribute``."""
    return [
        f"{name}:{node.lineno}: service.{node.attr}"
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute)
        and node.attr in _GATEWAY_NAMES
        and isinstance(node.value, ast.Name)
        and node.value.id == "service"
    ]


def test_the_reader_names_a_gateway_class_read_off_the_service() -> None:
    """A command that reads ``service.GatewayService`` is named with its line."""
    source = "from dev_org.service.loop import service\nx = service.GatewayService\ny = service.run\n"
    assert service_gateway_reads(source, "merge.py") == ["merge.py:2: service.GatewayService"]


def test_no_command_reads_a_gateway_class_off_the_service() -> None:
    """The merge, flow-lessons and delivery commands take their adapters from the board wiring."""
    src = SERVICE.parent
    offenders = [
        line
        for path in sorted(src.rglob("*.py"))
        for line in service_gateway_reads(path.read_text("utf-8"), path.relative_to(src).as_posix())
    ]
    assert offenders == [], "read these from board_wiring: " + ", ".join(offenders)


def test_what_the_wiring_hands_the_service_fits_the_core_gateway_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real board the service passes on fits the core's pull request protocols, not only a test double."""
    monkeypatch.setattr(settings, "read_key", lambda _name: "42")
    board = delivery_wiring.delivery_board("owner/repo")
    for contract in (gateway_contract.GitPrAdapter, gateway_contract.MergeAdapter):
        assert isinstance(board, contract), f"the delivery board does not fit {contract.__name__}"


class _WiredBoard:
    """A stand-in for the GitHub adapter the wiring picks, recording what reaches it."""

    def __init__(self) -> None:
        self.read: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        self.read.append(external_id)
        return {"id": external_id}

    def find_pr(self, *, branch: str) -> str | None:
        return f"pr-for-{branch}"


def test_the_delivery_gateway_acts_through_the_board_the_wiring_picked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Built as a delivery run builds it, the gateway reads and finds pull requests on the wiring's board."""
    wired = _WiredBoard()
    monkeypatch.setattr(board_wiring, "GitHubAdapter", lambda **_keys: wired)
    monkeypatch.setattr(settings, "read_key", lambda _name: "42")
    board = delivery_wiring.delivery_board("owner/repo")
    gateway = delivery_wiring.delivery_gateway(
        board=board, git=board, policy=make_policy(), journal=board_wiring.memory_journal()
    )
    assert gateway.read_issue("GH-3920") == {"id": "GH-3920"}
    assert gateway.find_pr(branch="t-GH-3920") == "pr-for-t-GH-3920"
    assert wired.read == ["GH-3920"]


def test_the_ready_check_reads_dependency_states_through_the_wiring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service's dependency reader is the wiring's: it asks gh about the repo, then its closed issues."""
    calls: list[tuple[list[str], str]] = []

    def run_gh(command: list[str], *, repo: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
        del timeout
        calls.append((command, repo))
        return subprocess.CompletedProcess(command, 0, stdout='[{"number": 7, "stateReason": "COMPLETED"}]')

    monkeypatch.setattr(board_wiring.gh_app_run, "run_gh", run_gh)
    states = service.closed_states_reader()("owner/repo", {"7"})
    assert set(states) == {"7"}
    assert calls[0][1] == "owner/repo"
    assert calls[0][0][1:3] == ["api", "graphql"]
    assert calls[1][0][1:4] == ["issue", "list", "-R"]


def test_the_fallback_journal_and_clock_come_from_the_wiring() -> None:
    """The wiring builds the in-memory journal and the one clock the service uses."""
    assert isinstance(board_wiring.memory_journal(), board_wiring.OperationJournal)
    assert callable(board_wiring.entry_clock())


def test_the_entry_service_asks_the_wiring_for_its_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building the REST and MCP entry service reads the clock from the wiring, so a swap there reaches it."""
    clocks: list[str] = []

    def entry_clock() -> object:
        clocks.append("asked")
        return lambda: None

    monkeypatch.setattr(board_wiring, "entry_clock", entry_clock)
    service.EntryService(store=object(), policy=object(), source="rest")  # type: ignore[arg-type]
    assert clocks == ["asked"]


def test_the_rest_and_mcp_entries_read_one_clock_from_the_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both entries take the same clock from the wiring, so their queue delays cannot drift apart."""
    asked: list[str] = []
    monkeypatch.setattr(board_wiring, "entry_clock", lambda: asked.append("clock") or (lambda: None))
    for source in ("rest", "mcp"):
        service.EntryService(store=object(), policy=object(), source=source)  # type: ignore[arg-type]
    assert asked == ["clock", "clock"]
