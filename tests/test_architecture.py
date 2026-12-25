"""Architecture guards: placement, import direction, and no cycles.

Four rules, each with a mechanical check so a mistake turns CI red
instead of passing silently:

1. Concrete adapters live in gateway/ or agents/, never in core/ (the A2A
   adapter that started this guard was written into core/extensions.py as
   a delivery convenience).
2. The core and the entry service import no adapter layer at all, protocols
   included: ``agents/``, ``gateway/`` and ``machines/``. The core owns the
   contracts its adapters fulfil in ``core/adapter_contracts/`` (ADR-DEV-043,
   section 4.1, ADR-DEV-012), and choosing an engine or adapter is a caller's job.
3. The module graph has no import cycles: each module depends only on
   layers below it (state <- policy/agents/gateway <- core), so a change
   in one module cannot ripple backward.
4. A module folder with a ``module.toml`` imports only the modules it lists
   there, so modules stay loosely coupled (ADR-DEV-036, issue #1028), and
   imports from a module that provides contracts only the names that carry
   them (MOD-R9, issue #1462).
5. The core and the commands never import the rented-machine vendors (providers/)
   or the container runtime (runtime/), and a provider adapter never imports
   agents/ or gateway/ (issue #346).
6. Chain, subnet and wallet words stay inside providers/, so vendor
   details cannot leak into the rest of the code (issue #346).
7. The terminal view is a Textual app and reads no keys from the terminal
   by hand (ADR-DEV-030, TUI-0, issue #1141).
8. Every optional step on the board loop is set by a caller outside core/,
   so a merged hook never sits unwired (issue #1326).

This file is the mechanism for the rules, so they are enforced on every
push rather than carried in a reviewer's memory.
"""

from __future__ import annotations

import ast
import pathlib
import re

from tests import test_architecture_store as whole_store_list
from tests.test_service_gateway_wiring import gateway_import_lines

from dev_org.agents import CodexAdapter
from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands import modules as module_map
from dev_org.core import ExtensionLifecycle
from dev_org.core.quality import measure as quality
from dev_org.core.quality import profile as quality_profile
from dev_org.gateway import A2AAdapter, GitHubAdapter, RedmineAdapter

ROOT = pathlib.Path(__file__).parent.parent
SRC = ROOT / "src" / "dev_org"
CORE = SRC / "core"

#: A class declaration whose name ends in Adapter or Client.
#: Group 1 is the name. The whole match covers the rest of the declaration
#: line so we can decide from the full declaration whether it is a Protocol.
ADAPTER_CLASS = re.compile(r"^class ([A-Za-z0-9_]+(?:Adapter|Client))\b(.*)$", re.MULTILINE)

#: The adapter layers the core and the entry service own no import into at all,
#: protocols included (ADR-DEV-043): the core defines the contracts they fulfil.
ADAPTER_LAYERS = ("agents", "gateway", "machines")
#: The contract in ``core/adapter_contracts/`` that now carries each moved module,
#: where a move has a single home (ADR-DEV-043). ``agents.protocol`` spans the
#: engine and language contracts, so the engine one stands in for its folder.
CONTRACT_FOR_IMPORT: dict[str, str] = {
    "dev_org.agents.protocol": "dev_org.core.adapter_contracts.engine",
    "dev_org.gateway.protocol": "dev_org.core.adapter_contracts.gateway",
    "dev_org.gateway.scenario_contract": "dev_org.core.adapter_contracts.scenario",
}


def _imports(path: pathlib.Path) -> list[str]:
    """Every ``from dev_org...`` / ``import dev_org...`` target in a module."""
    text = path.read_text()
    return re.findall(r"^(?:from|import) (dev_org\.[a-z_.]+)", text, re.MULTILINE)


def _contract_recommendation(module: str) -> str:
    """The contract in ``core/adapter_contracts/`` the caller should import instead."""
    for old, new in CONTRACT_FOR_IMPORT.items():
        if _within(module, old):
            return new
    # A concrete adapter or a layer root has no single contract yet; point at the
    # folder the core's contracts live in, never invent one that does not exist.
    return "dev_org.core.adapter_contracts"


def adapter_import_lines(source: str, name: str) -> list[str]:
    """Every import in ``source`` of an adapter layer, each naming the contract to use instead.

    An adapter layer is ``agents/``, ``gateway/`` or ``machines/`` (ADR-DEV-043).
    Only the installed modules are special-cased; a local protocol may still
    sit under one of these names, so the rule refuses it by layer alone.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names if alias.name.startswith("dev_org.")]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules = [f"{node.module}.{alias.name}" for alias in node.names]
        else:
            continue
        for module in modules:
            layer = module.split(".")[1] if module.startswith("dev_org.") else ""
            if layer not in ADAPTER_LAYERS:
                continue
            found.append(
                f"{name}:{node.lineno}: imports {module} -> use {_contract_recommendation(module)} instead"
            )
    return found


def test_no_concrete_adapter_classes_live_in_the_core_module():
    """A concrete adapter in core/ is a placement mistake, not a capability.

    Protocol ports may stay (StartupAdapter, CiAdapter); a concrete adapter
    — like the A2A adapter that started this guard — belongs in gateway/ or
    agents/.
    """
    offenders: list[str] = []
    for path in CORE.glob("*.py"):
        for name, rest in ADAPTER_CLASS.findall(path.read_text()):
            if "Protocol" not in rest:
                offenders.append(f"{path.name}:{name}")
    assert not offenders, (
        "concrete adapters live in gateway/ or agents/, not core/ (an adapter "
        "talks to something outside the core): " + ", ".join(offenders)
    )


def test_the_guard_recognizes_real_adapter_names():
    """Pin the signature so a loosening cannot silently widen the rule."""
    for cls in (A2AAdapter, GitHubAdapter, RedmineAdapter, CodexAdapter):
        assert ADAPTER_CLASS.match(f"class {cls.__name__}") is not None
    # A lifecycle service must not be flagged.
    assert ADAPTER_CLASS.match(f"class {ExtensionLifecycle.__name__}") is None


def test_the_core_and_the_service_import_no_adapter_layer() -> None:
    """The core imports no adapter layer, protocols included (ADR-DEV-043, epic #3322).

    The core owns the contracts its adapters fulfil in ``core/adapter_contracts/``,
    and ``service.py`` only passes adapters from the board wiring (issue #3920).
    Choosing an engine or board adapter is a caller's job, so a core or service
    import of ``agents/``, ``gateway/`` or ``machines/`` both leaks that adapter
    into the core and names the wrong address for its contract.
    """
    offences: list[str] = []
    for path in sorted(CORE.rglob("*.py")):
        offences.extend(adapter_import_lines(path.read_text(encoding="utf-8"), str(path.relative_to(CORE))))
    offences.extend(adapter_import_lines((SRC / "service.py").read_text(encoding="utf-8"), "service.py"))
    assert not offences, (
        "import the contract from core/adapter_contracts, never the adapter layer: " + ", ".join(offences)
    )


def test_a_core_import_of_an_adapter_protocol_names_the_contract_to_use(tmp_path: pathlib.Path) -> None:
    """A planted protocol import is refused with the file, the line and the contract to import instead."""
    core = tmp_path / "core"
    (core / "delivery").mkdir(parents=True)
    planted = core / "delivery" / "board.py"
    planted.write_text(
        "from dev_org.agents.protocol import AgentAdapter\n"
        "from dev_org.gateway.scenario_contract import CaseObservation\n",
        encoding="utf-8",
    )
    assert adapter_import_lines(planted.read_text(encoding="utf-8"), "delivery/board.py") == [
        (
            "delivery/board.py:1: imports dev_org.agents.protocol.AgentAdapter"
            " -> use dev_org.core.adapter_contracts.engine instead"
        ),
        (
            "delivery/board.py:2: imports dev_org.gateway.scenario_contract.CaseObservation"
            " -> use dev_org.core.adapter_contracts.scenario instead"
        ),
    ]


def test_the_core_imports_no_gateway_module() -> None:
    """No core file names the gateway layer, not even its protocols (epic #3322, issue #3691).

    The core owns the contracts its adapters fulfil in ``core/adapter_contracts/``
    (ADR-DEV-043), so an import of ``dev_org.gateway`` from core/ points the wrong way.
    """
    offenders: list[str] = []
    for path in sorted(CORE.rglob("*.py")):
        offenders.extend(gateway_import_lines(path.read_text(encoding="utf-8"), str(path.relative_to(CORE))))
    assert not offenders, "core/ imports the gateway layer: " + ", ".join(offenders)


def test_the_service_imports_no_gateway_module_and_a_new_import_is_named_by_line() -> None:
    """The service takes its adapters from the board wiring (issue #3920); a gateway import fails here."""
    offenders = gateway_import_lines((SRC / "service.py").read_text(encoding="utf-8"), "service.py")
    assert not offenders, "service.py imports the gateway; use board_wiring: " + ", ".join(offenders)
    planted = "import os\nfrom dev_org.gateway.clock import Clock\n"
    assert gateway_import_lines(planted, "service.py") == ["service.py:2: dev_org.gateway.clock.Clock"]


def test_core_modules_do_not_touch_the_engine_s_own_store():
    """The core never reads or writes a specific engine's storage directly.

    A concrete engine service — like the session-history reader that lived
    in core/ and named opencode's own tables — belongs in agents/ (or
    gateway/), never core/: the core depends on contracts, not on how a
    specific engine stores or serves its data (ADR-DEV-011). Two markers
    are enough to catch this class of mistake: opening a SQLite store
    (``sqlite3``) or making HTTP calls (``urllib``) from a core module.
    Neither appears in any legitimate core module today; if one ever does,
    it is a placement mistake to fix, not a rule to widen.
    """
    offenders: list[str] = []
    for path in CORE.glob("*.py"):
        text = path.read_text()
        markers = (
            ("import sqlite3", "sqlite3 (engine store)"),
            ("import urllib", "urllib (http client)"),
        )
        for marker, name in markers:
            if marker in text:
                offenders.append(f"{path.name}: {name}")
    assert not offenders, "core/ never touches a specific engine's store or http: " + ", ".join(offenders)


def _whole_store_names(path: pathlib.Path) -> list[str]:
    """Where a file imports, annotates or reaches the whole ``Store`` contract."""
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        named = getattr(node, "name", None) if isinstance(node, ast.alias) else None
        named = named or (node.id if isinstance(node, ast.Name) else None)
        named = named or (node.attr if isinstance(node, ast.Attribute) else None)
        if named == "Store" or (isinstance(node, ast.Constant) and node.value == "Store"):
            found.append(f"{path.relative_to(CORE)}:{node.lineno}")
    return found


def test_core_takes_no_whole_store():
    """Each core module names only the per-record contracts it calls (issue #3164)."""
    offenders = [where for path in sorted(CORE.rglob("*.py")) for where in _whole_store_names(path)]
    assert offenders == [], "core/ names the whole Store contract: " + ", ".join(offenders)


def test_no_unlisted_module_takes_the_whole_store():
    """A module outside the store and the joining entries takes ``Store`` only from the list (issue #3296)."""
    refused = whole_store_list.new_holders(whole_store_list.SRC, whole_store_list.ALLOWED)
    assert not refused, "; ".join(refused)


def test_every_listed_whole_store_holder_still_takes_it():
    """A listed module that took small contracts leaves the list in the same pull request (issue #3296)."""
    stale = whole_store_list.stale_entries(whole_store_list.SRC, whole_store_list.ALLOWED)
    assert not stale, "these no longer take the whole Store; drop them from ALLOWED: " + ", ".join(stale)


def test_the_module_graph_has_no_import_cycles():
    """The module graph is acyclic: each module depends only on lower layers.

    A cycle means a change in one module can ripple backward into the
    module that should own the decision. The layers are state (lowest),
    then policy/agents/gateway/runtime, then core (highest); an import must
    never point from a higher layer back into a higher one it already
    depends on in the other direction.
    """
    # Build the module -> imports graph over src/dev_org.
    modules: dict[str, set[str]] = {}
    for path in SRC.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        rel = str(path.relative_to(SRC)).replace("/", ".")[:-3]
        modules[rel] = set()
        for target in _imports(path):
            # Only intra-package edges matter for cycles.
            if target.startswith("dev_org."):
                modules[rel].add(target.removeprefix("dev_org."))

    # Kahn's algorithm: repeatedly remove a module with no incoming edges
    # from remaining modules; if any remain, there is a cycle.
    remaining = dict(modules)
    while True:
        removable = [name for name, deps in remaining.items() if not (deps & set(remaining))]
        if not removable:
            break
        for name in removable:
            del remaining[name]
    assert not remaining, "import cycle in the module graph: " + ", ".join(sorted(remaining))


#: The report modules whose cycle the quality measure found at ec02a454 (issue #1672).
REPORT_CYCLE = {"core.report", "core.report_text"}


def test_the_iteration_report_and_its_printed_page_form_no_cycle() -> None:
    """The quality measure finds no module cycle through the iteration report.

    On 18 Dec the measure's ``module_cycles`` held core.report <-> core.report_text:
    the printed page imported the report back (issue #1672, epic #1608). The split
    into the core/report/ folder (issue #1541) moved the shared shape down into
    core.report.model, so text and totals import it and nothing imports upward.
    The test reads the same measure ``dev-org quality`` uses, so it sees a
    cycle at module grain that a per-file graph would miss.
    """
    doc = quality.measure(SRC, adapter=PythonAdapter(), profile=quality_profile.load(ROOT))
    back = [c for c in doc["system"]["module_cycles"] if REPORT_CYCLE & set(c)]
    assert not back, f"the iteration report is in an import cycle again: {back}"


def test_the_quality_measure_finds_no_module_cycle_on_this_checkout() -> None:
    """No module cycle is left without its own cleanup issue (issue #1933, epic #1608).

    The 3 cycles measured on 18 Dec were broken by issues #1672, #1660 and #1659,
    and main at cc8bec3b reports none. A cycle that comes back fails here, and
    gets its own cleanup issue (docs/design/module-map.md) before it can merge.
    """
    doc = quality.measure(SRC, adapter=PythonAdapter(), profile=quality_profile.load(ROOT))
    cycles = doc["system"]["module_cycles"]
    assert cycles == [], f"module cycles need a cleanup issue each: {cycles}"


#: The file in a module folder that lists the modules it may use (ADR-DEV-036).
DECLARED_USES = "module.toml"


def _dev_org_targets(path: pathlib.Path) -> set[str]:
    """Every dev_org name a file imports, nested imports and ``from dev_org import x`` included."""
    targets: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            targets.update(alias.name for alias in node.names if alias.name.startswith("dev_org."))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and _within(node.module or "", "dev_org"):
            # ``from dev_org.commands import places`` uses dev_org.commands.places, not
            # all of dev_org.commands; a name that is no module still falls inside its own.
            targets.update(f"{node.module}.{alias.name}" for alias in node.names)
    return targets


def _within(target: str, module: str) -> bool:
    return target == module or target.startswith(module + ".")


def test_the_slice_grammar_never_imports_the_view_demo() -> None:
    """Every reader of an issue body rests on the grammar, so no demo module may reach it (issue #3370)."""
    targets = _dev_org_targets(CORE / "slice_parser.py")
    back = sorted(t for t in targets if _within(t, "dev_org.core.view_demo"))
    assert not back, f"take the shared marks from core/demo_marks.py instead: {back}"


def undeclared_imports(folder: pathlib.Path, modules: list[module_map.Module] | None = None) -> list[str]:
    """Each import into a module or contract the folder does not name, or of a name not provided.

    A module that provides contracts may be reached only through their names (MOD-R9).

    The folder's own ``tests/`` are left out: they may drive the whole command line.
    """
    declared = module_map.read_module(folder / DECLARED_USES)
    known = module_map.read_modules(SRC) if modules is None else modules
    known = [other for other in known if other.name != declared.name] + [declared]
    allowed = module_map.allowed_names(declared, known)
    code = [path for path in sorted(folder.rglob("*.py")) if "tests" not in path.relative_to(folder).parts]
    offenders = []
    for path in code:
        targets = _dev_org_targets(path)
        offenders += [
            f"{declared.name} ({path.name}) imports {target}, which it does not declare"
            for target in sorted(targets)
            if not any(_within(target, name) for name in allowed)
        ]
        offenders += [f"{line} ({path.name})" for line in module_map.unprovided(declared, targets, known)]
    return offenders


def test_every_module_imports_only_the_modules_it_declares():
    # A module that so far states only what it provides has its uses checked once it lists them.
    folders = [module.folder for module in module_map.read_modules(SRC) if module.uses is not None]
    assert folders, "no module folder declares what it uses"
    offenders = [line for folder in folders for line in undeclared_imports(folder)]
    assert not offenders, "\n".join(offenders)


def test_the_terminal_view_declares_its_uses_and_keeps_to_them():
    assert (SRC / "tui" / DECLARED_USES).is_file()
    assert undeclared_imports(SRC / "tui") == []


#: What reading the loop's trace by hand looks like: its file, or the reader that tails it.
#: The view draws from the view documents alone (TUI-1, issue #1342).
TRACE_READS = ("follow.jsonl", "TraceTail")


def trace_reads(folder: pathlib.Path) -> list[str]:
    """Each place the view's own code in ``folder`` reads the loop's trace instead of a document."""
    code = [path for path in sorted(folder.rglob("*.py")) if "tests" not in path.relative_to(folder).parts]
    return [
        f"{path.relative_to(folder)} reads the trace through {word}"
        for path in code
        for word in TRACE_READS
        if word in path.read_text(encoding="utf-8")
    ]


def test_the_terminal_view_never_reads_the_loops_trace_itself() -> None:
    """``dev-org top`` builds its world from view documents only, so it agrees with ``--json`` (TUI-1)."""
    assert trace_reads(SRC / "tui") == []


def test_the_trace_rule_catches_a_view_that_opens_the_trace(tmp_path: pathlib.Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text('TRACE = "follow.jsonl"\n')
    (tmp_path / "ok.py").write_text("from dev_org.commands import follow\n")
    (tmp_path / "bad.py").write_text('open(home / "follow.jsonl")\nTraceTail(path)\n')
    assert trace_reads(tmp_path) == [
        "bad.py reads the trace through follow.jsonl",
        "bad.py reads the trace through TraceTail",
    ]


#: Modules that read keys from the terminal by hand, which the view never uses (TUI-0).
HAND_KEY_MODULES = ("termios", "tty", "curses")
#: The file that holds the view's Textual app (TUI-0, issue #1141).
VIEW_APP = "top.py"
#: Files still reading keys by hand. Issue #1239 moved ``dev-org top`` onto the Textual app,
#: so none is left; this list may only shrink.
HAND_KEY_LEFTOVERS: frozenset[str] = frozenset()


def _top_level_imports(path: pathlib.Path) -> set[str]:
    """The top-level package of every import in a module, wherever it stands."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split(".")[0])
    return found


def textual_breaches(folder: pathlib.Path, leftovers: frozenset[str] = frozenset()) -> list[str]:
    """Each way the view in ``folder`` breaks TUI-0: keys read by hand, or an app without Textual."""
    code = [path for path in sorted(folder.rglob("*.py")) if "tests" not in path.relative_to(folder).parts]
    breaches = [
        f"{path.relative_to(folder)} reads keys by hand through {name}"
        for path in code
        if path.name not in leftovers
        for name in sorted(_top_level_imports(path) & set(HAND_KEY_MODULES))
    ]
    app = folder / VIEW_APP
    if not app.is_file() or "textual" not in _top_level_imports(app):
        breaches.append(f"{VIEW_APP} does not import Textual")
    return breaches


def test_the_terminal_view_is_a_textual_app_and_reads_no_keys_by_hand() -> None:
    """ADR-DEV-030 builds the view on Textual; a hand-made key loop is a breach (TUI-0)."""
    assert textual_breaches(SRC / "tui", HAND_KEY_LEFTOVERS) == []


def test_each_leftover_hand_key_reader_still_reads_keys_by_hand() -> None:
    """A leftover that no longer reads keys by hand must leave the list, so it only shrinks."""
    for name in HAND_KEY_LEFTOVERS:
        path = SRC / "tui" / name
        assert path.is_file(), f"{name} is gone; remove it from HAND_KEY_LEFTOVERS"
        assert _top_level_imports(path) & set(HAND_KEY_MODULES), (
            f"{name} no longer reads keys by hand; remove it from HAND_KEY_LEFTOVERS"
        )


def test_the_textual_rule_catches_hand_read_keys_and_an_app_without_textual(tmp_path: pathlib.Path) -> None:
    view = tmp_path / "tui"
    (view / "tests").mkdir(parents=True)
    (view / VIEW_APP).write_text("from textual.app import App\n")
    (view / "tests" / "test_keys.py").write_text("import termios\n")
    assert textual_breaches(view) == []

    (view / "keys.py").write_text("import termios\nimport tty\n\ndef f():\n    from curses import wrapper\n")
    (view / VIEW_APP).write_text("import sys\n")
    assert textual_breaches(view) == [
        "keys.py reads keys by hand through curses",
        "keys.py reads keys by hand through termios",
        "keys.py reads keys by hand through tty",
        f"{VIEW_APP} does not import Textual",
    ]


def test_an_import_outside_the_declared_list_is_refused_and_listed_ones_pass(tmp_path: pathlib.Path) -> None:
    module = tmp_path / "tui"
    (module / "tests").mkdir(parents=True)
    (module / DECLARED_USES).write_text(
        '[module]\nname = "dev_org.tui"\nuses = ["dev_org.cli_view", "dev_org.state.forms"]\n'
    )
    (module / "fine.py").write_text(
        "from dev_org import cli_view\nfrom dev_org.state import forms\nfrom dev_org.tui import model\n"
    )
    (module / "tests" / "test_x.py").write_text("from dev_org import cli\n")
    assert undeclared_imports(module, []) == []

    (module / "bad.py").write_text(
        "def f():\n    from dev_org.core import service\n    import dev_org.gateway.github\n"
    )
    assert undeclared_imports(module, []) == [
        "dev_org.tui (bad.py) imports dev_org.core.service, which it does not declare",
        "dev_org.tui (bad.py) imports dev_org.gateway.github, which it does not declare",
    ]


def test_the_stall_watch_keeps_to_its_uses_and_an_unlisted_import_is_refused(tmp_path: pathlib.Path) -> None:
    # The stall watch's real list, checked like the merge step's folder (issue #2141).
    stall = SRC / "core" / "stall"
    assert undeclared_imports(stall) == []
    sample = tmp_path / "stall"
    sample.mkdir()
    (sample / DECLARED_USES).write_text((stall / DECLARED_USES).read_text())
    (sample / "fine.py").write_text("from dev_org.core import merge_pass\nfrom dev_org.state import forms\n")
    (sample / "bad.py").write_text("from dev_org.core.merge import service\n")
    assert undeclared_imports(sample, []) == [
        "dev_org.core.stall (bad.py) imports dev_org.core.merge.service, which it does not declare",
    ]


#: One provided contract, as a module.toml lists it, for the samples below.
ENGINE_ENTRY = (
    '{ contract = "engine", version = 1, form = "protocol", '
    'names = ["dev_org.agents.protocol"], file = "e.md" }'
)


def _declare(folder: pathlib.Path, text: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / DECLARED_USES).write_text(text)


def test_an_import_of_a_name_another_module_does_not_provide_is_refused(tmp_path: pathlib.Path) -> None:
    engine = ENGINE_ENTRY
    _declare(tmp_path / "agents", f'[module]\nname = "dev_org.agents"\nprovides = [{engine}]\n')
    _declare(tmp_path / "tui", '[module]\nname = "dev_org.tui"\nuses = ["dev_org.agents:engine@1"]\n')
    known = [module_map.read_module(tmp_path / name / DECLARED_USES) for name in ("agents", "tui")]
    (tmp_path / "tui" / "fine.py").write_text("from dev_org.agents.protocol import AgentAdapter\n")
    assert undeclared_imports(tmp_path / "tui", known) == []

    (tmp_path / "tui" / "bad.py").write_text("from dev_org.agents import acp_adapter\n")
    assert undeclared_imports(tmp_path / "tui", known) == [
        "dev_org.tui (bad.py) imports dev_org.agents.acp_adapter, which it does not declare",
        "dev_org.tui imports dev_org.agents.acp_adapter, which dev_org.agents does not provide (bad.py)",
    ]


def test_a_module_naming_the_whole_provider_still_may_not_reach_its_internals(tmp_path: pathlib.Path) -> None:
    engine = ENGINE_ENTRY
    _declare(tmp_path / "agents", f'[module]\nname = "dev_org.agents"\nprovides = [{engine}]\n')
    _declare(tmp_path / "tui", '[module]\nname = "dev_org.tui"\nuses = ["dev_org.agents"]\n')
    known = [module_map.read_module(tmp_path / name / DECLARED_USES) for name in ("agents", "tui")]
    (tmp_path / "tui" / "bad.py").write_text("import dev_org.agents.claude_code\n")
    assert undeclared_imports(tmp_path / "tui", known) == [
        "dev_org.tui imports dev_org.agents.claude_code, which dev_org.agents does not provide (bad.py)",
    ]


def test_a_folder_inside_the_provider_may_use_the_providers_own_helpers(tmp_path: pathlib.Path) -> None:
    # The contract hides the provider's internals from other modules, not from its own sub-folders.
    engine = ENGINE_ENTRY
    _declare(tmp_path / "agents", f'[module]\nname = "dev_org.agents"\nprovides = [{engine}]\n')
    _declare(tmp_path / "acp", '[module]\nname = "dev_org.agents.acp"\nuses = ["dev_org.agents.brief"]\n')
    known = [module_map.read_module(tmp_path / name / DECLARED_USES) for name in ("agents", "acp")]
    (tmp_path / "acp" / "fine.py").write_text("from dev_org.agents.brief import decided_first\n")
    assert undeclared_imports(tmp_path / "acp", known) == []

    (tmp_path / "acp" / "bad.py").write_text("import dev_org.agents.claude_code\n")
    assert undeclared_imports(tmp_path / "acp", known) == [
        "dev_org.agents.acp (bad.py) imports dev_org.agents.claude_code, which it does not declare",
    ]


def test_every_contract_is_written_down_and_every_used_contract_is_provided() -> None:
    found = module_map.read_modules(SRC)
    assert {"dev_org.agents", "dev_org.gateway", "dev_org.tui"} <= {module.name for module in found}
    assert module_map.contract_problems(found) == []


def test_a_use_of_a_contract_version_nobody_provides_is_reported(tmp_path: pathlib.Path) -> None:
    _declare(tmp_path / "tui", '[module]\nname = "dev_org.tui"\nuses = ["dev_org.agents:engine@2"]\n')
    found = [module_map.read_module(tmp_path / "tui" / DECLARED_USES)]
    assert module_map.contract_problems(found) == [
        "dev_org.tui uses dev_org.agents:engine@2, which is not provided"
    ]


#: Which packages each layer may never import (rule 5, issue #346).
ENGINES_AND_BOARDS = ("dev_org.agents", "dev_org.gateway")
MACHINES = ("dev_org.machines", "dev_org.providers", "dev_org.runtime")
FORBIDDEN_IMPORTS = {"core": MACHINES, "commands": MACHINES, "providers": ENGINES_AND_BOARDS}


#: The core modules the runtime may read: the places values in core-common (issue #3473).
ALLOWED_VALUE_MODULES: tuple[str, ...] = ("dev_org.core.places",)


def _is_forbidden(target: str, forbidden: tuple[str, ...]) -> bool:
    """Whether ``target`` falls in a ``forbidden`` package and is not an allowed value module."""
    if any(_within(target, allowed) for allowed in ALLOWED_VALUE_MODULES):
        return False
    return any(_within(target, package) for package in forbidden)


def forbidden_imports(folder: pathlib.Path, forbidden: tuple[str, ...]) -> list[str]:
    """Each import from code under ``folder`` into one of the ``forbidden`` packages."""
    return [
        f"{path.relative_to(folder)}: imports {target}"
        for path in sorted(folder.rglob("*.py"))
        if "__pycache__" not in path.parts
        for target in sorted(_dev_org_targets(path))
        if _is_forbidden(target, forbidden)
    ]


def test_the_core_and_the_commands_never_import_the_machines_layer() -> None:
    """Commands ask core/machines_door.py; machines_choice.py picks the adapter (issue #3502)."""
    offenders = forbidden_imports(CORE, MACHINES) + forbidden_imports(SRC / "commands", MACHINES)
    assert not offenders, "ask core/machines_door.py instead: " + ", ".join(offenders)


def test_the_runtime_reads_its_places_without_importing_the_core() -> None:
    """The runtime reads only the core's places values (issue #2239, issue #3473)."""
    offenders = forbidden_imports(SRC / "runtime", ("dev_org.core",))
    assert not offenders, "runtime/ must not import core/: " + ", ".join(offenders)
    doc = quality.measure(SRC, adapter=PythonAdapter(), profile=quality_profile.load(ROOT))
    up = [edge for edge in doc["upward"] if edge["from"] == "runtime"]
    assert not up, f"the runtime imports upward again: {up}"


def test_the_runtime_may_read_only_the_cores_places_module() -> None:
    """The allowance for the places module lets no other core import through."""
    assert not _is_forbidden("dev_org.core.places.Places", ("dev_org.core",))
    assert _is_forbidden("dev_org.core.limits.lanes_for", ("dev_org.core",))
    assert _is_forbidden("dev_org.core.placesmore", ("dev_org.core",))


def test_provider_adapters_never_import_agents_or_gateway() -> None:
    """A provider rents machines; it does not drive engines or talk to the board."""
    offenders = forbidden_imports(SRC / "providers", FORBIDDEN_IMPORTS["providers"])
    assert not offenders, "providers/ must not import agents/ or gateway/: " + ", ".join(offenders)


def test_the_import_rules_catch_a_sample_of_each_mistake(tmp_path: pathlib.Path) -> None:
    core = tmp_path / "core"
    (core / "delivery").mkdir(parents=True)
    (core / "fine.py").write_text("from dev_org.agents import protocol\n")
    (core / "delivery" / "bad.py").write_text(
        "from dev_org.providers import jobs\ndef f():\n    import dev_org.runtime.podman\n"
    )
    assert forbidden_imports(core, FORBIDDEN_IMPORTS["core"]) == [
        "delivery/bad.py: imports dev_org.providers.jobs",
        "delivery/bad.py: imports dev_org.runtime.podman",
    ]
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "bad.py").write_text(
        "from dev_org.gateway.github import GitHubAdapter\nimport dev_org.agents\n"
    )
    assert forbidden_imports(providers, FORBIDDEN_IMPORTS["providers"]) == [
        "bad.py: imports dev_org.agents",
        "bad.py: imports dev_org.gateway.github.GitHubAdapter",
    ]


#: Chain, subnet and wallet words that belong only in providers/ (rule 6).
#: A bare "chain" is left out: the code says "dependency chain" in plain use.
CHAIN_WORDS = (
    "subnet",
    "wallet",
    "hotkey",
    "coldkey",
    "netuid",
    "subtensor",
    "metagraph",
    "extrinsic",
    "blockchain",
    "on-chain",
)
#: One of the words, plural too, alone or as part of a snake_case name.
CHAIN_WORD = re.compile(
    r"(?<![a-z])((?:" + "|".join(map(re.escape, CHAIN_WORDS)) + r")s?)(?![a-z])", re.IGNORECASE
)


def chain_words_outside_providers(src: pathlib.Path) -> list[str]:
    """Each line under ``src`` outside ``providers/`` that names a chain word."""
    return [
        f"{path.relative_to(src)}:{number}: {match.group(1)}"
        for path in sorted(src.rglob("*.py"))
        if "__pycache__" not in path.parts and path.relative_to(src).parts[0] != "providers"
        for number, line in enumerate(path.read_text().splitlines(), start=1)
        for match in [CHAIN_WORD.search(line)]
        if match
    ]


def test_chain_words_stay_inside_the_provider_adapters() -> None:
    offenders = chain_words_outside_providers(SRC)
    assert not offenders, "chain, subnet and wallet words belong in providers/ only:\n" + "\n".join(offenders)


def test_the_chain_word_rule_catches_a_sample_and_spares_plain_chains(tmp_path: pathlib.Path) -> None:
    (tmp_path / "providers").mkdir()
    (tmp_path / "core").mkdir()
    (tmp_path / "providers" / "rent.py").write_text("WALLET = 'w'\nnetuid = 4\n")
    (tmp_path / "core" / "plain.py").write_text("# a dependency chain, a toolchain\nsubnetwork_mask = 1\n")
    assert chain_words_outside_providers(tmp_path) == []
    (tmp_path / "core" / "leak.py").write_text("x = 1\nmy_wallet_path = 'p'\n# pays Subnets on-chain\n")
    assert chain_words_outside_providers(tmp_path) == [
        "core/leak.py:2: wallet",
        "core/leak.py:3: Subnets",
    ]


def _optional_steps(cls_file: pathlib.Path, cls_name: str) -> list[str]:
    """The class's fields declared ``X | None = None``: optional steps a caller sets."""
    tree = ast.parse(cls_file.read_text())
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls_name:
            return [
                item.target.id
                for item in node.body
                if isinstance(item, ast.AnnAssign)
                and isinstance(item.target, ast.Name)
                and isinstance(item.value, ast.Constant)
                and item.value.value is None
                and "| None" in ast.unparse(item.annotation)
            ]
    return []


def unwired_steps(src: pathlib.Path, cls_file: pathlib.Path, cls_name: str) -> list[str]:
    """Optional steps nothing outside core/ ever assigns (issue #1326)."""
    assigned: set[str] = set()
    for path in src.rglob("*.py"):
        if path.relative_to(src).parts[0] == "core":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            targets = node.targets if isinstance(node, ast.Assign) else []
            assigned |= {t.attr for t in targets if isinstance(t, ast.Attribute)}
    return [name for name in _optional_steps(cls_file, cls_name) if name not in assigned]


def test_every_optional_board_loop_step_is_wired_by_a_caller() -> None:
    unwired = unwired_steps(SRC, CORE / "board_loop" / "loop.py", "BoardLoop")
    assert not unwired, f"BoardLoop steps no caller outside core/ sets: {unwired}"


def test_the_unwired_step_rule_catches_a_sample(tmp_path: pathlib.Path) -> None:
    (tmp_path / "core").mkdir()
    (tmp_path / "commands").mkdir()
    loop = tmp_path / "core" / "loop.py"
    loop.write_text("class Loop:\n    a: int | None = None\n    b: str | None = None\n    c: int = 0\n")
    (tmp_path / "core" / "self.py").write_text("loop.b = 1\n")
    (tmp_path / "commands" / "work.py").write_text("loop.a = 1\n")
    assert unwired_steps(tmp_path, loop, "Loop") == ["b"]


#: dev-org's own repository, which only ``hub_repo.py`` may name as a default
#: (DEL-R60, ADR-DEV-030): a hub serves the project its settings name (issue #1357).
OWN_REPOSITORY = "roykollensvendsen/dev-org"

#: Modules that still hold the name, each with the reason it is let through.
#: An entry leaves this list when its module reads ``hub_repo.hub_repository()``.
OWN_REPOSITORY_ALLOWED: dict[str, str] = {
    "commands/audit.py": "read-only board audit; not yet moved to the hub's setting",
    "commands/doctor/checks.py": "names the repository it checks; not yet moved to the hub's setting",
    "commands/flow.py": "the project label of the flow report; not yet moved to the hub's setting",
    "commands/flow_hourly.py": "the project label of the hourly flow; not yet moved to the hub's setting",
    "commands/status/health_gather.py": "read-only health view; not yet moved to the hub's setting",
    "commands/issue_check.py": "read-only issue check; not yet moved to the hub's setting",
    "commands/log.py": "the project an empty log view names; not yet moved to the hub's setting",
    "commands/status/show_gather.py": "read-only issue view; not yet moved to the hub's setting",
    "commands/transcript.py": "read-only transcript view; not yet moved to the hub's setting",
}


def own_repository_holders(src: pathlib.Path) -> list[str]:
    """Modules under ``commands/``, and ``service.py``, holding dev-org's own repository as a string."""
    files = [*sorted((src / "commands").rglob("*.py")), src / "service.py"]
    return [
        path.relative_to(src).as_posix()
        for path in files
        if path.exists()
        and any(
            isinstance(node, ast.Constant) and node.value == OWN_REPOSITORY
            for node in ast.walk(ast.parse(path.read_text()))
        )
    ]


def test_commands_name_no_repository_but_the_hub_s_own() -> None:
    holders = own_repository_holders(SRC)
    unexplained = [name for name in holders if name not in OWN_REPOSITORY_ALLOWED]
    assert not unexplained, f"read hub_repo.hub_repository() instead of {OWN_REPOSITORY!r}: {unexplained}"
    stale = sorted(set(OWN_REPOSITORY_ALLOWED) - set(holders))
    assert not stale, f"allow-list entries whose module no longer names the repository: {stale}"
    assert all(reason.strip() for reason in OWN_REPOSITORY_ALLOWED.values())


def test_the_own_repository_rule_catches_a_sample(tmp_path: pathlib.Path) -> None:
    (tmp_path / "commands").mkdir()
    (tmp_path / "commands" / "pick.py").write_text(f'repo = "{OWN_REPOSITORY}"\n')
    (tmp_path / "commands" / "clean.py").write_text('repo = "other/project"\n')
    (tmp_path / "service.py").write_text(f'URL = "https://github.com/{OWN_REPOSITORY}/pull"\n')
    assert own_repository_holders(tmp_path) == ["commands/pick.py"]


#: Core modules nothing running reaches yet, each with the open issue whose closing takes it off the list.
UNWIRED_CORE: dict[str, str] = {
    **{
        f"dev_org.core.{name}": "wired in or removed: issue #2036"
        for name in [
            "blind_judge",
            "blind_questions",
            "blind_test",
            "board_review",
            "budget",
            "build",
            "builder_test",
            "contract_talk",
            "delivery.issue_text",
            "delivery.quality_proof",
            "generation_lock",
            "held_out",
            "iteration",
            "iteration_report",
            "left_out",
            "module_experts",
            "module_learning",
            "partial_end",
            "scorecard",
            "slice_merge",
            "slicing",
            "task_set",
            "tolerance",
            "version",
            "view_demo",
            "workspace_prune",
        ]
    },
}


def _module_files(src: pathlib.Path) -> dict[str, pathlib.Path]:
    """Every module of the package under ``src`` by dotted name, test files left out."""
    files: dict[str, pathlib.Path] = {}
    for path in src.rglob("*.py"):
        parts = path.relative_to(src.parent).with_suffix("").parts
        if "tests" in parts or "__pycache__" in parts or parts[-1].startswith("test_"):
            continue
        files[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return files


def _base(node: ast.ImportFrom, name: str, path: pathlib.Path) -> str:
    """The absolute module a ``from ... import`` names, relative imports resolved."""
    if not node.level:
        return node.module or ""
    package = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]
    package = package[: len(package) - node.level + 1]
    return ".".join([*package, *([node.module] if node.module else [])])


def _uses(name: str, path: pathlib.Path, known: set[str]) -> set[str]:
    """The known modules one module loads: imports, relative ones, and module names as strings."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _base(node, name, path)
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
    # Loading a.b.c runs a and a.b too, so each package on the way is used.
    return {".".join(m.split(".")[:i]) for m in found for i in range(1, m.count(".") + 2)} & known


def unreached_core(src: pathlib.Path, scripts: pathlib.Path | None = None) -> list[str]:
    """Core modules the running program never loads, from the CLI, every command and CI's scripts."""
    files = _module_files(src)
    package = src.name
    todo = [m for m in files if m == f"{package}.cli" or _within(m, f"{package}.commands")]
    for script in sorted(scripts.glob("*.py")) if scripts else []:
        files[f"script:{script.stem}"] = script
        todo.append(f"script:{script.stem}")
    reached: set[str] = set()
    while todo:
        name = todo.pop()
        if name not in reached:
            reached.add(name)
            todo.extend(_uses(name, files[name], set(files)) - reached)
    return sorted(m for m in files if _within(m, f"{package}.core") and m not in reached)


def test_every_core_module_is_reached_by_the_running_program() -> None:
    """A core policy nothing running imports is not delivered (issue #2028).

    Issues #1957, #1982 and #1984 each added a core module whose own tests
    passed while no command loaded it. The reach starts at ``dev_org.cli``,
    every module under ``dev_org/commands/`` and the ``scripts/`` CI runs;
    tests do not count.
    """
    unreached = unreached_core(SRC, ROOT / "scripts")
    unexplained = [m for m in unreached if m not in UNWIRED_CORE]
    assert not unexplained, f"core modules only tests reach; wire them in or list them: {unexplained}"
    stale = sorted(set(UNWIRED_CORE) - set(unreached))
    assert not stale, f"listed as unwired but now reached; drop them from the list: {stale}"
    assert all(re.search(r"issue #\d+", why) for why in UNWIRED_CORE.values())


def test_the_reach_rule_catches_a_core_module_only_tests_or_dead_code_import(tmp_path: pathlib.Path) -> None:
    pkg = tmp_path / "pkg"
    for folder in ("commands", "core", "core/tests"):
        (pkg / folder).mkdir(parents=True)
        (pkg / folder / "__init__.py").write_text("")
    (pkg / "__init__.py").write_text("")
    (pkg / "cli.py").write_text("from pkg.commands import run\n")
    (pkg / "commands" / "run.py").write_text(
        "from ..core import used\nimport importlib\nimportlib.import_module('pkg.core.lazy')\n"
    )
    (pkg / "core" / "used.py").write_text("from . import helper\n")
    (pkg / "core" / "helper.py").write_text("")
    (pkg / "core" / "lazy.py").write_text("")
    (pkg / "core" / "orphan.py").write_text("from pkg.core import dead_end\n")
    (pkg / "core" / "dead_end.py").write_text("")
    (pkg / "core" / "only_tested.py").write_text("")
    (pkg / "core" / "tests" / "test_only.py").write_text("from pkg.core import only_tested\n")
    assert unreached_core(pkg) == ["pkg.core.dead_end", "pkg.core.only_tested", "pkg.core.orphan"]
