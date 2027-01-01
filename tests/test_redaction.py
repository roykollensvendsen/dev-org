"""Redaction: secrets are hidden before a transcript is shown (issue #2630).

The transcript readers call the redaction module and it knows nothing of
them, so hiding secrets can be read and tested without a session store.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.adapters.agents import session_history
from dev_org.core.observe.quality.quality.profile import CLEAN
from dev_org.entries.commands import transcript
from dev_org.foundation.support import redaction
from dev_org.foundation.support.redaction import redact, redact_strict


def _imported_names(module_file: str) -> set[str]:
    """Every module a file imports, and every name it takes from one, dotted."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(Path(module_file).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def test_the_session_reader_imports_redaction_and_never_the_reverse() -> None:
    """The reader depends on redaction; redaction names nothing of the reader."""
    reader = _imported_names(session_history.__file__)
    assert {
        "dev_org.foundation.support.redaction.redact",
        "dev_org.foundation.support.redaction.redact_strict",
    } <= reader

    assert not [name for name in _imported_names(redaction.__file__) if "session_history" in name]


def test_redaction_is_a_foundation_module_that_imports_nothing_of_dev_org() -> None:
    """Every layer may hide secrets, so the module sits at the bottom and reads no other."""
    assert CLEAN.layer_of("redaction") == "support"
    assert not [name for name in _imported_names(redaction.__file__) if name.startswith("dev_org")]
    assert not (Path(session_history.__file__).parents[2] / "adapters" / "agents" / "redaction.py").exists()


def test_the_transcript_command_hides_secrets_without_the_engine_adapters() -> None:
    """The command takes the strict gate from the foundation and imports no adapter."""
    command = _imported_names(transcript.__file__)
    assert "dev_org.foundation.support.redaction.redact_strict" in command
    assert not [name for name in command if name.startswith("dev_org.adapters.agents")]


def test_secrets_are_hidden_and_ordinary_text_is_unchanged() -> None:
    """A nested sensitive key and a token in text are masked; the rest stays."""
    source = {
        "steps": [
            {"input": {"Password": "hunter2", "path": "src/shop.py"}},
            "call it with token=abc123def456 now",
            "fix the failing test",
        ],
        "count": 3,
    }

    assert redact(source) == {
        "steps": [
            {"input": {"Password": "[REDACTED]", "path": "src/shop.py"}},
            "call it with [REDACTED] now",
            "fix the failing test",
        ],
        "count": 3,
    }


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("push with ghp_abcdefghij1234567890 today", "push with [REDACTED] today"),
        ("password: hunter2 on the host", "password: [REDACTED] on the host"),
        ("psql postgres://admin:s3cret@db.example/shop", "psql [REDACTED]"),  # fixture-password
        ("SHOP_MODE=live pytest", "SHOP_MODE=[REDACTED] pytest"),
        ("read src/shop.py and fix the test", "read src/shop.py and fix the test"),
    ],
)
def test_the_strict_gate_hides_secrets_and_keeps_ordinary_text(text: str, shown: str) -> None:
    """The transcript command's gate masks only the secret part of a text."""
    assert redact_strict(text) == shown
