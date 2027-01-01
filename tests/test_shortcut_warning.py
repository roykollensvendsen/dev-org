"""The pull request's warning about each new shortcut past the core, on two small checkouts (issue #3879)."""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

#: A profile whose layers are one adapter, the service and one interface.
PROFILE = """[quality]
layers = { gateway = 0, service = 1, commands = 2 }
members = { gateway = "gateway", service = "service", commands = "commands" }
"""
#: A command that goes through the front door, and one that already holds a shortcut.
ON_BASE = "from dev_org import service\nfrom dev_org.gateway import client\n"
COMMAND = "src/dev_org/commands/ship.py"
#: The end of each warning line: the front door to use instead.
DOOR = "import it through the service layer (dev_org.service.loop.service)."


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


shortcut_warning = _load("shortcut_warning")


def _checkout(root: Path, command: str) -> Path:
    package = root / "src" / "dev_org"
    for folder in ("gateway", "service", "commands"):
        (package / folder).mkdir(parents=True)
        (package / folder / "__init__.py").write_text("")
    (package / "gateway" / "client.py").write_text("X = 1\n")
    (package / "service" / "door.py").write_text("from dev_org.gateway import client\n")
    (root / COMMAND).write_text(command)
    (root / ".devorg").mkdir()
    (root / ".devorg" / "quality.toml").write_text(PROFILE)
    return root


def _warned(tmp_path: Path, head: str, capsys: pytest.CaptureFixture[str]) -> list[str]:
    base = _checkout(tmp_path / "base", ON_BASE)
    changed = _checkout(tmp_path / "head", head)
    assert shortcut_warning.main(["--base", str(base), "--head", str(changed)]) == 0
    return capsys.readouterr().out.splitlines()


def test_a_new_shortcut_is_warned_with_its_place(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    head = "# moved down\n" + ON_BASE + "import dev_org.gateway.client as again\n"
    lines = _warned(tmp_path, head, capsys)
    assert lines == [f"{COMMAND}:4 imports dev_org.gateway.client, which reaches the adapter gateway; {DOOR}"]


def test_no_new_shortcut_prints_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _warned(tmp_path, "# moved down\n" + ON_BASE, capsys) == []
    assert _warned(tmp_path / "removed", "from dev_org import service\n", capsys) == []


def _step() -> str:
    """The ``run`` line of the layer warning job's step that runs the shortcut warning."""
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text()
    job = re.search(r"^  layer-warning:\n(.*?)(?=^  [a-z][a-z-]*:\n|\Z)", workflow, re.MULTILINE | re.DOTALL)
    assert job, "no layer-warning job in checks.yml"
    step = re.search(r"continue-on-error: true\n\s+run: (.*shortcut_warning\.py.*)", job.group(1))
    assert step, "the layer-warning job does not run the shortcut warning, or lets it fail the job"
    return step.group(1)


def _run_step(head: Path, temp: Path) -> subprocess.CompletedProcess[str]:
    """The job's step, run in ``head`` with ``temp`` as the runner's folder that holds the base."""
    env = {**os.environ, "RUNNER_TEMP": str(temp), "PYTHONPATH": str(ROOT / "src")}
    command = _step().replace("uv run python", sys.executable)
    return subprocess.run(
        ["bash", "-e", "-c", command], cwd=head, env=env, capture_output=True, text=True, check=False
    )


def test_the_warning_never_fails_the_job(tmp_path: Path) -> None:
    _checkout(tmp_path / "base", ON_BASE)
    head = _checkout(tmp_path / "head", ON_BASE + "from dev_org.gateway.client import X\n")
    (head / "scripts").symlink_to(SCRIPTS)
    ran = _run_step(head, tmp_path)
    assert ran.returncode == 0, ran.stderr
    where = f"{COMMAND}:3 imports dev_org.gateway.client.X, which reaches the adapter gateway;"
    assert ran.stdout.splitlines() == [f"::warning title=New shortcut past the core::{where} {DOOR}"]
    assert _run_step(head, tmp_path / "no-base").returncode == 0
