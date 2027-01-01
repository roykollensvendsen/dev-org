"""The checks of ``doctor`` are kept apart from its report (issue #1793).

Every check returns a plain row, or None for a note with nothing to say,
and prints nothing; the report renders the rows it is given.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
from datetime import UTC, datetime

import pytest

import dev_org
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.run.machines import machine_door
from dev_org.core.run.sessions import tmux as tmux_sessions
from dev_org.entries.cli import durable_store
from dev_org.entries.commands.doctor import checks, report
from dev_org.entries.commands.doctor.checks import _check_engine, _check_log
from dev_org.service.loop import checkout_staleness

#: The checkout's root, where the quality measure reads the source from.
ROOT = pathlib.Path(__file__).resolve().parents[1]

#: The checks the doctor package makes itself, by the name it gives each.
OWN_CHECKS = (
    "_check_program",
    "_check_folders",
    "_check_scratch_disk",
    "_check_github",
    "_check_main",
    "_check_clone",
    "_check_engine",
    "_check_log",
    "_check_tmux",
    "_check_loop",
    "_check_leftovers",
    "_kept_note",
    "_leftover_process_note",
)


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No tool is installed and no probe runs, so no check reaches the machine or the network."""
    monkeypatch.setattr(checks.shutil, "which", lambda _name: None)
    monkeypatch.setattr(checks, "_run", lambda *_a, **_k: None)
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)
    monkeypatch.setattr(durable_store, "open_store", lambda **_k: None)
    monkeypatch.setattr(tmux_sessions, "tmux_available", lambda: False)


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize("name", OWN_CHECKS)
def test_every_check_returns_a_result_without_printing(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    result = getattr(checks, name)()
    assert result is None or isinstance(result, checks.Row)
    if result is not None:
        assert result.name
        assert result.state in {"ok", "note", "MISSING"}
    assert capsys.readouterr() == ("", "")


def test_the_report_renders_rows_it_is_given_without_checking_anything() -> None:
    rows = [checks.Row(name=name, state="ok", found="fine") for name in checks.CHECK_NAMES]
    rows[8] = checks.Row("model", "MISSING", "no model", fix="name one")
    kept = checks.Row("kept", "note", "one folder")
    lines = report.render(rows, [kept], datetime(2026, 12, 19, tzinfo=UTC))
    assert lines[0] == "1 of 14 missing: model, 2 notes"
    assert lines[1].startswith(f"{checks.REPO}, checked ")
    names = [line.split()[0] for line in lines[3:] if line.startswith("  ") and not line.startswith("   ")]
    assert names[-3:] == ["isolation", "kept", "model"]


def _doctor_files() -> list[pathlib.Path]:
    """Every Python file of the doctor package."""
    return sorted(pathlib.Path(str(checks.__file__)).parent.glob("*.py"))


def test_no_file_of_the_doctor_names_the_whole_store() -> None:
    """The checks and the report take no ``Store``, by import, annotation or attribute (issue #3467)."""
    files = _doctor_files()
    assert {"checks.py", "report.py"} <= {path.name for path in files}
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "Store" not in [alias.name for alias in node.names], path.name
            assert "Store" not in (getattr(node, "id", None), getattr(node, "attr", None)), path.name


#: The adapter layers a command reaches only through a core door (epic #3322).
ADAPTER_LAYERS = (
    "dev_org.machines",
    "dev_org.adapters.gateway",
    "dev_org.adapters.agents",
    "dev_org.adapters.machines.providers",
    "dev_org.adapters.machines.runtime",
)


#: The package the doctor's files sit in, which a relative import starts from.
DOCTOR_PACKAGE = ("dev_org", "entries", "commands", "doctor")


def _from_names(node: ast.ImportFrom) -> list[str]:
    """The full names a ``from ... import`` reaches: the module, and each name taken from it."""
    base = ".".join(DOCTOR_PACKAGE[: len(DOCTOR_PACKAGE) - node.level + 1]) if node.level else ""
    module = ".".join(part for part in (base, node.module or "") if part)
    return [module, *(f"{module}.{alias.name}" for alias in node.names)]


def _imported_from(source: str) -> list[str]:
    """Every name a doctor file's source imports, with relative and package imports made full."""
    nodes = list(ast.walk(ast.parse(source)))
    names = [alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names]
    return names + [name for node in nodes if isinstance(node, ast.ImportFrom) for name in _from_names(node)]


def _imported(path: pathlib.Path) -> list[str]:
    """Every module a file imports from, by its full name."""
    return _imported_from(path.read_text(encoding="utf-8"))


def _reaches_an_adapter(names: list[str]) -> list[str]:
    return [name for name in names if name.startswith(ADAPTER_LAYERS)]


def test_no_file_of_the_doctor_imports_an_adapter_layer() -> None:
    """The doctor reaches machine facts through the core's door, never an adapter (issue #3520)."""
    for path in _doctor_files():
        assert _reaches_an_adapter(_imported(path)) == [], path.name


@pytest.mark.parametrize(
    "line",
    [
        "from dev_org.adapters.gateway import github",
        "from dev_org.adapters.machines import providers",
        "from ....adapters.agents import acp",
        "def late():\n    import dev_org.adapters.machines.runtime.tmux",
    ],
)
def test_the_adapter_guard_sees_every_form_of_import(line: str) -> None:
    """A package, relative or late import into an adapter is caught, not only a plain one (issue #5131)."""
    assert _reaches_an_adapter(_imported_from(line)) != []
    assert _reaches_an_adapter(_imported_from("from ..core import machine_door")) == []


def test_doctor_has_no_shortcut() -> None:
    """The doctor's module holds no shortcut import past the core's door (epic #3322, issue #3520)."""
    doc = quality.measure(ROOT / "src" / "dev_org", adapter=PythonAdapter())
    record = next(module for module in doc["modules"] if module["module"] == "entries.commands.doctor")
    assert record["shortcuts"] == 0
    assert record["shortcut_lines"] == []


def test_the_quality_report_lists_no_doctor_file_as_taking_the_whole_store(tmp_path: pathlib.Path) -> None:
    """The ``whole_store`` list of ``dev-org quality --json``, over the doctor's files (issue #3467)."""
    root = pathlib.Path(str(dev_org.__file__)).parent
    adapter = PythonAdapter()
    facts = [adapter.read(root, path) for path in _doctor_files()]
    assert all(str(fact.path).startswith("entries/commands/doctor/") for fact in facts)
    assert quality_history.whole_store(facts) == []
    wide = tmp_path / "dev_org" / "entries" / "commands" / "doctor"
    wide.mkdir(parents=True)
    (wide / "wide.py").write_text("from dev_org.foundation.state import Store\n", encoding="utf-8")
    assert quality_history.whole_store([adapter.read(tmp_path / "dev_org", wide / "wide.py")]) == [
        "entries/commands/doctor/wide.py"
    ]


def test_the_log_check_needs_only_an_answer_from_the_log(monkeypatch: pytest.MonkeyPatch) -> None:
    """A double with no record operation at all is enough for the doctor to find the log in place."""
    monkeypatch.setattr(durable_store, "open_store", lambda **_k: object())
    row = _check_log()
    assert (row.name, row.state) == ("log", "ok")
    rows = [checks.Row(name=name, state="ok", found="fine") for name in checks.CHECK_NAMES if name != "log"]
    lines = report.render([*rows, row], [], datetime(2026, 12, 23, tzinfo=UTC))
    assert lines[0] == "all 14 in place, 1 note"
    assert any(line.split()[:2] == ["log", "ok"] for line in lines)


class _StubMachine:
    """A machine for the core's door with opencode installed at a version, or not at all."""

    def __init__(self, version: str | None) -> None:
        self.version = version

    def find(self, program: str) -> str | None:
        return f"/stub/{program}" if self.version is not None else None

    def ask(self, args: list[str]) -> machine_door.Answer | None:
        assert args[1:] == ["--version"]
        return machine_door.Answer(0, f"{self.version}\n")


def _report(engine_row: checks.Row) -> list[str]:
    others = [name for name in checks.CHECK_NAMES if name != "engine"]
    rows = [checks.Row(name=name, state="ok", found="fine") for name in others]
    return report.render([*rows, engine_row], [], datetime(2026, 12, 23, tzinfo=UTC))


@pytest.mark.parametrize("version", ["1.4.0", None])
def test_doctor_report_is_unchanged(version: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    """What doctor prints before is printed unchanged after, on the same faked machine (issue #3520)."""
    monkeypatch.setattr(checks.shutil, "which", lambda name: None if version is None else f"/stub/{name}")
    done = subprocess.CompletedProcess(["opencode"], 0, stdout=f"{version}\n", stderr="")
    monkeypatch.setattr(checks, "_run", lambda *_a, **_k: done)
    local = _report(_check_engine())
    stub = _report(_check_engine(_StubMachine(version)))
    assert stub == local
    found = "1.4.0" if version else "opencode is not installed"
    assert any(line.split()[:1] == ["engine"] and found in line for line in stub)
