"""The core and the entry service import no adapter layer, protocols included (issue #4134).

ADR-DEV-043 moved the contracts adapters fulfil into ``core/adapter_contracts/``,
so the core no longer needs ``agents/``, ``gateway/`` or the machines family
(``machines``, ``providers``, ``runtime``) for anything. This guard reads every
import in ``core/`` and ``service.py`` with :mod:`ast`, lazy and type-checking
imports included, and refuses each one into those layers with its file, its
line and the contract in ``dev_org.model.contracts.adapter_contracts`` to import instead.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
CORE = SRC / "core"
CONTRACTS = "dev_org.model.contracts.adapter_contracts"
#: The packages that hold adapters, which the core and the service never import; the
#: machines family (``providers``, ``runtime``) sits inside ``machines`` (ADR-DEV-047).
ADAPTER_LAYERS = ("agents", "gateway", "machines")
#: Where the contract of each moved module now lives (ADR-DEV-043). The engine
#: protocol also carried the language contract; the engine one stands for both.
CONTRACT_FOR: dict[str, str] = {
    "dev_org.adapters.agents.protocol": f"{CONTRACTS}.engine",
    "dev_org.adapters.gateway.protocol": f"{CONTRACTS}.gateway",
    "dev_org.adapters.gateway.scenario_contract": f"{CONTRACTS}.scenario",
}


def contract_for(module: str) -> str:
    """The contract to import instead of ``module``, or the contracts folder when none is single."""
    for old, new in CONTRACT_FOR.items():
        if module == old or module.startswith(old + "."):
            return new
    return CONTRACTS


def _imported(node: ast.Import | ast.ImportFrom) -> list[str]:
    """The dotted names one import statement reads; a relative import names none."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if node.module and not node.level:
        return [f"{node.module}.{alias.name}" for alias in node.names]
    return []


def _is_adapter(module: str) -> bool:
    parts = module.split(".")
    return parts[:2] == ["dev_org", "adapters"] and len(parts) > 2 and parts[2] in ADAPTER_LAYERS


def adapter_import_lines(source: str, name: str) -> list[str]:
    """Each import of an adapter layer in ``source``, as ``name:line: module -> contract``."""
    nodes = ast.walk(ast.parse(source))
    statements = [node for node in nodes if isinstance(node, ast.Import | ast.ImportFrom)]
    return [
        f"{name}:{node.lineno}: imports {module} -> use {contract_for(module)} instead"
        for node in statements
        for module in _imported(node)
        if _is_adapter(module)
    ]


def _lines_of(path: pathlib.Path, name: str) -> list[str]:
    return adapter_import_lines(path.read_text(encoding="utf-8"), name)


def core_adapter_imports(core: pathlib.Path, service: pathlib.Path) -> list[str]:
    """Every adapter import under ``core`` and in ``service``, named relative to the package."""
    files = sorted(
        path
        for path in core.rglob("*.py")
        if "__pycache__" not in path.parts and "tests" not in path.relative_to(core).parts
    )
    named = [(path, str(path.relative_to(core.parent))) for path in files] + [(service, service.name)]
    return [line for path, name in named for line in _lines_of(path, name)]


def test_the_core_and_the_service_import_no_adapter_layer() -> None:
    """Criterion 2: on this checkout no such import is left, protocol modules included."""
    offences = core_adapter_imports(CORE, SRC / "service" / "loop" / "service.py")
    assert offences == [], "import the contract from core/adapter_contracts: " + ", ".join(offences)


def test_the_quality_report_shows_no_core_import_of_an_adapter_layer() -> None:
    """Criterion 2: the measure behind ``dev-org quality --json`` finds no core edge into an adapter layer."""
    doc = quality.measure(SRC, adapter=PythonAdapter(), profile=quality_profile.load(SRC.parents[1]))
    adapters = {"agents", "gateway", "machines"}
    core = [m for m in doc["modules"] if m["layer"] == "core"]
    upward = [e for m in core for e in m["upward_lines"] if e["to_layer"] in adapters]
    edges = [e for e in doc["layer_edges"] if e["from"] == "core" and e["to"] in adapters]
    assert upward == [], upward
    assert edges == [], edges


def test_a_planted_core_import_of_the_engine_protocol_is_refused_by_name(tmp_path: pathlib.Path) -> None:
    """Criterion 3: a temporary core module importing the engine protocol is named with its contract."""
    core = tmp_path / "core"
    (core / "delivery").mkdir(parents=True)
    (core / "delivery" / "board.py").write_text(
        "from dev_org.core import labels\n"
        "from dev_org.adapters.agents.protocol import AgentAdapter\n"
        "def f():\n"
        "    import dev_org.adapters.machines.runtime.podman\n",
        encoding="utf-8",
    )
    service = tmp_path / "service.py"
    service.write_text("from dev_org.adapters.gateway.scenario_contract import Case\n", encoding="utf-8")
    use = f"-> use {CONTRACTS}"
    assert core_adapter_imports(core, service) == [
        f"core/delivery/board.py:2: imports dev_org.adapters.agents.protocol.AgentAdapter {use}.engine instead",
        f"core/delivery/board.py:4: imports dev_org.adapters.machines.runtime.podman {use} instead",
        f"service.py:1: imports dev_org.adapters.gateway.scenario_contract.Case {use}.scenario instead",
    ]
