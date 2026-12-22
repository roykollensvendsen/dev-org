"""What counts as an engine reading a secret file (issue #2901).

The calls are put to the adapter's own guard, the one a live session asks
before each tool runs, so the answers hold wherever the rules are written.
"""

from __future__ import annotations

import pytest

from dev_org.agents.claude_code import ClaudeCodeAdapter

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
