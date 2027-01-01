"""What counts as an engine reading a secret file (issue #2901).

The calls are put to the adapter's own guard, the one a live session asks
before each tool runs, so the answers hold wherever the rules are written.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.adapters.agents import claude_code, credential_reads
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter

SOURCE = Path(__file__).resolve().parents[5] / "src" / "dev_org"
RULES_FILE = SOURCE / "adapters" / "agents" / "credential_reads.py"

#: The rules a secret-file read is judged by, under the names they are defined with.
_RULES = {
    "CREDENTIAL_FILES",
    "_CREDENTIAL_NAMES",
    "_OPERATOR_PLACES",
    "_READ_REDIRECT",
    "_READ_VERB",
    "command_reads_credential",
    "is_credential_path",
    "read_targets",
}

#: Calls the guard refuses: each reads a key file, or reaches for the operator's own.
_REFUSED = [
    ("Read", {"file_path": "~/.config/dev-org/keys.env"}),
    ("Read", {"file_path": "/srv/app/.env.local"}),
    ("Read", {"file_path": "/srv/app/DEV-ORG-APP.PEM"}),
    ("Glob", {"pattern": "**/auth.json"}),
    ("Grep", {"pattern": "token", "path": "config/keys.env"}),
    ("Bash", {"command": "cat keys.env"}),
    ("Bash", {"command": "cd config && head -n 1 .env"}),
    ("Bash", {"command": "cp dev-org-app.pem /tmp/x"}),
    ("Bash", {"command": "wc -c < keys.env"}),
    ("Bash", {"command": "wc -c < 'config/auth.json'"}),
    ("Bash", {"command": "grep token ~/.claude/auth.json"}),
    ("Bash", {"command": "grep KEY $HOME/keys.env"}),
    ("Bash", {"command": "python -c \"(Path.home() / 'keys.env').read_text()\""}),
]

#: Calls the guard allows: no key file is named, or its name is only written down.
_ALLOWED = [
    ("Read", {"file_path": "src/main.py"}),
    ("Read", {"file_path": 7}),
    ("Read", {}),
    ("Write", {"file_path": "tests/keys.env"}),
    ("Bash", {}),
    ("Bash", {"command": "cat README.md"}),
    ("Bash", {"command": "ls ~/.config/dev-org"}),
    ("Bash", {"command": "grep -rn 'keys.env' src/dev_org"}),
    ("Bash", {"command": "cat README.md; echo keys.env"}),
    ("Bash", {"command": "echo 'KEYS_FILE = tmp_path / \"keys.env\"' >> tests/test_keys.py"}),
]


@pytest.mark.parametrize(
    ("tool", "tool_input", "answer"),
    [(*call, "deny") for call in _REFUSED] + [(*call, "allow") for call in _ALLOWED],
)
def test_the_same_calls_count_as_reading_a_secret_file(
    tool: str, tool_input: dict[str, object], answer: str
) -> None:
    assert ClaudeCodeAdapter().refusals.decide(tool, tool_input).behavior == answer


def _defined(path: Path) -> set[str]:
    """The functions and assigned names at the top of a file; an import defines nothing."""
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def _imported(path: Path) -> set[str]:
    """Every module a file imports, wherever the import stands; a relative one starts with a dot."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
    return modules


def test_the_secret_file_rules_live_in_one_file() -> None:
    assert _defined(RULES_FILE) >= _RULES
    # A copy left behind under the old private name counts as a second home too.
    spellings = _RULES | {f"_{name}" for name in _RULES}
    elsewhere = {
        str(path.relative_to(SOURCE)): sorted(found)
        for path in SOURCE.rglob("*.py")
        if path != RULES_FILE and (found := _defined(path) & spellings)
    }
    assert elsewhere == {}
    assert _imported(RULES_FILE) == {"__future__", "re"}
    assert claude_code.CREDENTIAL_FILES is credential_reads.CREDENTIAL_FILES
