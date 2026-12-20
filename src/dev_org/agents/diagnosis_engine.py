"""A diagnosis session on Claude Code, on the operator's subscription (t-GH-2026).

The failure diagnosis policy (``dev_org.core.failure_diagnosis``) only knows
the ``DiagnosisEngine`` contract: one ``diagnose(prompt) -> str``. This adapter
fills it by running ``claude -p`` once in the dev-org checkout, so the session
can read the code, run checks and open the pull request or issue it ends on.

A session that is missing, fails or runs past its time gives an empty answer
rather than raising: the policy then records the diagnosis as ``none``, and
the loop that journaled the failure goes on.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: The longest one diagnosis session may run before it is cut.
SESSION_TIMEOUT_S = 1800


class ClaudeCodeDiagnosis:
    """Run one Claude Code print-mode session per diagnosis."""

    def __init__(self, cwd: Path | None = None, timeout_s: int = SESSION_TIMEOUT_S) -> None:
        """Hold the folder the session works in and how long it may run."""
        self.cwd = cwd
        self.timeout_s = timeout_s

    def diagnose(self, prompt: str) -> str:
        """The session's final text, or an empty string when it gave none."""
        return run_session(prompt, self.cwd, self.timeout_s)


def run_session(prompt: str, cwd: Path | None, timeout_s: int) -> str:
    """Run ``claude -p`` on the prompt; its output, or an empty string when it gave none."""
    if shutil.which("claude") is None:
        return ""
    try:
        result = subprocess.run(
            ["/usr/bin/env", "claude", "-p"],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
            cwd=cwd,
        )
    except subprocess.TimeoutExpired, OSError:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout
