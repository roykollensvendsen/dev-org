"""The pull request's layer warning script, on two small checkouts (issue #3326)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "layer_warning.py"
SPEC = importlib.util.spec_from_file_location("layer_warning", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
layer_warning = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(layer_warning)

RULES = """[quality]
layers = { low = 0, mid = 1, top = 2 }
members = { low = "low", mid = "mid", top = "top" }
paths = { low = [], mid = ["low"], top = ["mid"] }
"""
NO_PATHS = """[quality]
layers = { low = 0, mid = 1, top = 2 }
members = { low = "low", mid = "mid", top = "top" }
"""


def _checkout(root: Path, settings: str, top: str) -> Path:
    package = root / "src" / "dev_org"
    package.mkdir(parents=True)
    (package / "low.py").write_text("X = 1\n")
    (package / "mid.py").write_text("from dev_org import low\n")
    (package / "top.py").write_text(top)
    (root / ".devorg").mkdir()
    (root / ".devorg" / "quality.toml").write_text(settings)
    return root


def _run(tmp_path: Path, settings: str) -> tuple[int, str]:
    base = _checkout(tmp_path / "base", settings, "from dev_org import mid\n")
    head = _checkout(tmp_path / "head", settings, "from dev_org import mid, low\n")
    out = tmp_path / "comment.md"
    code = layer_warning.main(["--base", str(base), "--head", str(head), "--out", str(out)])
    return code, out.read_text()


def test_a_change_adding_a_rule_break_writes_the_comment(tmp_path: Path, capsys) -> None:
    code, text = _run(tmp_path, RULES)
    assert code == 0
    assert "`top` -> `low`: the top layer may not import the low layer" in text
    assert "1 layer rule breaks" in capsys.readouterr().out


def test_a_watched_command_that_imports_more_gets_a_warning_naming_the_imports(
    tmp_path: Path, capsys
) -> None:
    """A pull request raising a watched command's fan-out is warned, and the script still exits 0 (issue #6936)."""
    settings = (
        RULES.replace('top = ["mid"] }', 'top = ["mid", "low"] }') + 'watched_commands = { Top = ["top"] }\n'
    )
    code, text = _run(tmp_path, settings)
    assert code == 0
    assert text.startswith("<!-- dev-org:layer-warning -->\nCommands that now import more modules.")
    assert "- `top`: fan-out 1 to 2, new imports `low`." in text
    assert "may not import" not in text
    assert "raises the fan-out of 1 watched commands" in capsys.readouterr().out


def test_a_profile_without_path_rules_writes_no_comment_and_says_so(tmp_path: Path, capsys) -> None:
    code, text = _run(tmp_path, NO_PATHS)
    assert code == 0
    assert text == ""
    assert "path rules between layers are not set up" in capsys.readouterr().out
