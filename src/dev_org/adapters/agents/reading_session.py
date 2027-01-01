"""One Claude Code session that may only read the code, with its tokens counted (issue #4501).

:class:`ClaudeCodeReader` runs ``claude -p`` in a worktree of its own, made
from ``origin/main``, with the three reading tools and no other: no shell, no
edit and no MCP server. The output is a stream of JSON lines rather than the
final text, so a session cut at its time limit still shows the tokens it had
spent. A session that is missing, fails or runs out of time says so in
``error`` and never raises.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.adapters.agents.diagnosis_engine import own_worktree
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

#: The longest one reading session may run before it is cut.
TIME_LIMIT_S = 900

_READ_KINDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


@dataclass(frozen=True)
class Reading:
    """What one session gave: its final words, its tokens, and why it gave no answer."""

    text: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    error: str = ""


def _messages(output: str) -> Iterator[dict[str, object]]:
    """The JSON objects of the stream; a line cut in the middle is left out."""
    for line in output.splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            yield message


def _usage(holder: object) -> Mapping[str, object]:
    usage = holder.get("usage") if isinstance(holder, dict) else None
    return usage if isinstance(usage, dict) else {}


def _count(usages: Iterable[Mapping[str, object]], kinds: tuple[str, ...]) -> int:
    counts = (usage.get(kind) for usage in usages for kind in kinds)
    return sum(count for count in counts if isinstance(count, int))


def _turns(messages: Iterable[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """Each turn's own tokens; a turn is written once per block, so the last one counts."""
    said = [message.get("message") for message in messages if message.get("type") == "assistant"]
    return list({str(turn.get("id")): _usage(turn) for turn in said if isinstance(turn, dict)}.values())


def _failure(final: Mapping[str, object]) -> str:
    """Why the session's closing message is no answer; empty when it is one."""
    if final and not final.get("is_error"):
        return ""
    return f"the session failed: {str(final.get('result') or 'no result')[:200]}"


def read_stream(output: str, error: str = "") -> Reading:
    """The session's final words and tokens; the turns' own tokens when it was cut before its end."""
    messages = list(_messages(output))
    final = next((m for m in reversed(messages) if m.get("type") == "result"), {})
    usages = [_usage(final)] if final else _turns(messages)
    error = error or _failure(final)
    text = "" if error else str(final.get("result") or "")
    return Reading(text, _count(usages, _READ_KINDS), _count(usages, ("output_tokens",)), error)


def _as_text(output: str | bytes | None) -> str:
    return output.decode(errors="replace") if isinstance(output, bytes) else output or ""


class ClaudeCodeReader:
    """Ask Claude Code one prompt that it answers by reading ``origin/main``."""

    def __init__(self, checkout: Path, time_limit_s: int = TIME_LIMIT_S, work: Path | None = None) -> None:
        """Hold the shared checkout, the time limit and the folder the worktree goes in."""
        self.checkout = checkout
        self.time_limit_s = time_limit_s
        self.work = work

    def __call__(self, prompt: str) -> Reading:
        """The session's answer, or a :class:`Reading` that says why there is none."""
        if shutil.which("claude") is None:
            return Reading(error="claude is not installed")
        work = self.work if self.work is not None else forms.diagnosis_work_dir()
        try:
            with own_worktree(self.checkout, work) as tree:
                return self._run(prompt, tree)
        except (subprocess.SubprocessError, OSError) as error:
            return Reading(error=f"the session could not run: {error}"[:300])

    def _run(self, prompt: str, tree: Path) -> Reading:
        try:
            done = subprocess.run(
                [
                    "/usr/bin/env",
                    "claude",
                    "-p",
                    "--output-format",
                    "stream-json",
                    "--verbose",
                    "--strict-mcp-config",
                    "--tools",
                    "Read,Grep,Glob",
                ],
                input=prompt,
                capture_output=True,
                text=True,
                timeout=self.time_limit_s,
                check=False,
                cwd=tree,
            )
        except subprocess.TimeoutExpired as cut:
            return read_stream(_as_text(cut.stdout), f"cut at its limit of {self.time_limit_s} seconds")
        failed = f"claude exited {done.returncode}: {done.stderr.strip()[:200]}" if done.returncode else ""
        return read_stream(done.stdout, failed)


__all__ = ["TIME_LIMIT_S", "ClaudeCodeReader", "Reading", "read_stream"]
