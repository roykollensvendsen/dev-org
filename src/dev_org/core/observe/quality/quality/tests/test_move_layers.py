"""``dev-org move`` names each upward import a move created, and keeps type-only imports (issue #3759)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.quality.quality import moved_upward
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile
from dev_org.model.contracts.adapter_contracts.language import FileFacts

if TYPE_CHECKING:
    from pathlib import Path

_COMMAND = '''"""A command."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

NAME = "tool"


def helper(where: Path) -> str:
    return f"{NAME} {where}"


def run() -> str:
    return NAME
'''


def _tree(root: Path) -> None:
    """A dev_org tree: a command in the top layer and an empty module in the agents layer."""
    pkg = root / "src" / "dev_org"
    for folder in (
        pkg,
        pkg / "entries",
        pkg / "entries" / "commands",
        pkg / "adapters",
        pkg / "adapters" / "agents",
    ):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "__init__.py").write_text("")
    (pkg / "entries" / "commands" / "tool.py").write_text(_COMMAND)
    (pkg / "adapters" / "agents" / "helper.py").write_text(
        '"""The target."""\n\nfrom __future__ import annotations\n'
    )


def test_a_move_keeps_type_only_imports_and_names_the_upward_import_it_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("rope")
    _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    args = ["move", "src/dev_org/entries/commands/tool.py", "helper", "src/dev_org/adapters/agents/helper.py"]
    assert cli.main(args) == 1
    out = capsys.readouterr().out
    target = (tmp_path / "src" / "dev_org" / "adapters" / "agents" / "helper.py").read_text()
    assert "if TYPE_CHECKING:\n    from pathlib import Path\n" in target
    assert "def helper" in target
    line = next(n for n, text in enumerate(target.splitlines(), 1) if "dev_org.entries.commands.tool" in text)
    assert (
        f"upward import created: src/dev_org/adapters/agents/helper.py:{line} imports entries.commands.tool"
        in out
    )


def test_a_move_that_creates_no_upward_import_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("rope")
    _tree(tmp_path)
    (tmp_path / "src" / "dev_org" / "entries" / "commands" / "other.py").write_text(
        '"""Another command."""\n'
    )
    monkeypatch.chdir(tmp_path)
    assert (
        cli.main(
            [
                "move",
                "src/dev_org/entries/commands/tool.py",
                "helper",
                "src/dev_org/entries/commands/other.py",
            ]
        )
        == 0
    )
    assert "upward import created" not in capsys.readouterr().out


def _facts(path: str, *imports: str) -> FileFacts:
    lines = tuple(range(1, len(imports) + 1))
    return FileFacts(path, 1, (), (), imports, import_lines=lines)


def test_created_leaves_out_upward_imports_the_files_already_held() -> None:
    known = {"adapters.agents", "entries.commands.tool", "model.board.board"}
    before = [_facts("adapters/agents/a.py", "model.board.board.Board")]
    after = [_facts("adapters/agents/a.py", "model.board.board.Board", "entries.commands.tool.NAME")]
    created = moved_upward.created(before, after, known, CLEAN)
    assert created == ["adapters/agents/a.py:2 imports entries.commands.tool"]


def test_upward_in_finds_nothing_when_the_profile_has_no_layers() -> None:
    files = [_facts("adapters/agents/a.py", "entries.commands.tool.NAME")]
    assert (
        moved_upward.upward_in(files, {"adapters.agents", "entries.commands.tool"}, Profile(ranks={})) == []
    )


def _declared_tree(root: Path, uses: str) -> None:
    """A command module that declares ``uses``, and a declared target module beside it."""
    _tree(root)
    pkg = root / "src" / "dev_org"
    commands, agents = pkg / "entries" / "commands", pkg / "adapters" / "agents"
    (commands / "module.toml").write_text(f'[module]\nname = "dev_org.entries.commands"\nuses = [{uses}]\n')
    (agents / "module.toml").write_text('[module]\nname = "dev_org.adapters.agents"\nuses = []\n')
    (commands / "tool.py").write_text(_COMMAND + "\n\ndef use() -> str:\n    return helper(None)\n")


def test_a_move_names_an_import_the_module_does_not_declare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("rope")
    _declared_tree(tmp_path, "")
    monkeypatch.chdir(tmp_path)
    assert (
        cli.main(
            [
                "move",
                "src/dev_org/entries/commands/tool.py",
                "helper",
                "src/dev_org/adapters/agents/helper.py",
            ]
        )
        == 1
    )
    out = capsys.readouterr().out
    assert (
        "undeclared import: dev_org.entries.commands (tool.py) imports dev_org.adapters.agents.helper" in out
    )
    assert "which it does not declare" in out


def test_a_move_within_declared_modules_names_no_undeclared_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("rope")
    _declared_tree(tmp_path, '"dev_org.adapters.agents"')
    (tmp_path / "src" / "dev_org" / "entries" / "commands" / "other.py").write_text(
        '"""Another command."""\n'
    )
    monkeypatch.chdir(tmp_path)
    assert (
        cli.main(
            [
                "move",
                "src/dev_org/entries/commands/tool.py",
                "helper",
                "src/dev_org/entries/commands/other.py",
            ]
        )
        == 0
    )
    assert "undeclared import" not in capsys.readouterr().out
