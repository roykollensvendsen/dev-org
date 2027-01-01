"""The engine seam (GEN-R44, GEN-E19): a scripted engine, no model called.

``DEVORG_ENGINE_SCRIPT`` names a file of the scripted engine's steps, one
JSON object per line: a ``dev-org.engine-script.v1`` header, then one step
per line for one issue's attempt, each with the time it happens at. A patch
a step names lies beside the file. The steps are ``edit`` (apply a patch in
the working copy), ``commit`` (commit the working copy with a message),
``say``, ``ask``, ``refuse``, ``die`` and ``end`` (the attempt's report and
what the engine says it used). Any step may name the ``session`` id the
engine gave its session. A step can only come after its attempt has
started; an attempt with no ``end`` runs until its time is used up.

The engine plays every step due by the clock's time and reports what each
step did, so the caller (the composition root) can write the log's events
for each fact at the time the step says it happened. This adapter never
calls a model and never costs money (GEN-R44).
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.clock import Clock, parse_clock
from dev_org.model.contracts.adapter_contracts import seam_names

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

#: The setting that names the scripted engine's file (GEN-R44).
SCRIPT_ENV = seam_names.SCRIPT_ENV

#: The header line's schema name (GEN-E19).
SCRIPT_SCHEMA = "dev-org.engine-script.v1"

#: The step kinds GEN-E19 names.
STEP_KINDS = frozenset({"edit", "commit", "say", "ask", "refuse", "die", "end"})

_DIFF_PATH = re.compile(r"^diff --git a/(.*?) b/(.*)$")


@dataclass(frozen=True)
class EngineStep:
    """One line of the script: what the engine does, and when."""

    number: int
    issue: int
    attempt: int
    at: datetime
    do: str
    patch: str | None = None
    message: str | None = None
    text: str | None = None
    question: str | None = None
    reason: str | None = None
    report: str | None = None
    used: dict[str, object] | None = None
    session: str | None = None


@dataclass
class StepResult:
    """What one played step did, for the log's events."""

    step: EngineStep
    files: list[str] = field(default_factory=list)
    commit: str | None = None
    subject: str | None = None
    files_changed: int | None = None
    ended: bool = False


class ScriptError(RuntimeError):
    """The script file cannot be read or does not hold the GEN-E19 shape."""


def load_steps(script_path: pathlib.Path) -> list[EngineStep]:
    """The script's steps in file order, checked against the GEN-E19 shape."""
    try:
        text = script_path.read_text(encoding="utf-8")
    except OSError:
        msg = f"the engine script cannot be read: {script_path}"
        raise ScriptError(msg) from None
    steps: list[EngineStep] = []
    for number, line in enumerate(text.splitlines(), start=1):
        data = _read_line(line, number, script_path)
        if data is not None and data.get("schema") != SCRIPT_SCHEMA:
            steps.append(_step_from(data, number))
    return steps


def _read_line(line: str, number: int, script_path: pathlib.Path) -> dict[str, object] | None:
    """One script line as a JSON object, or None for a blank line."""
    stripped = line.strip()
    if not stripped:
        return None
    try:
        data = json.loads(stripped)
    except ValueError:
        msg = f"engine script line {number} is not JSON: {script_path}"
        raise ScriptError(msg) from None
    if not isinstance(data, dict):
        msg = f"engine script line {number} is not an object"
        raise ScriptError(msg)
    return data


def _step_time(data: dict[str, object], number: int) -> datetime:
    """The time a step happens at, refused when missing or not ISO 8601."""
    at_raw = data.get("at")
    if not isinstance(at_raw, str):
        msg = f"engine script line {number}: the step has no time"
        raise ScriptError(msg)
    try:
        return parse_clock(at_raw)
    except ValueError:
        msg = f"engine script line {number}: the step's time is not ISO 8601: {at_raw!r}"
        raise ScriptError(msg) from None


def _words(data: dict[str, object], key: str) -> str | None:
    """One optional text field of a step, None when absent or not text."""
    value = data.get(key)
    return value if isinstance(value, str) else None


def _number(data: dict[str, object], key: str) -> int:
    """One numeric field of a step, 0 when absent."""
    value = data.get(key)
    return int(value) if isinstance(value, (int, float, str)) and value else 0


def _step_from(data: dict[str, object], number: int) -> EngineStep:
    """One step line as an ``EngineStep``, refused when its kind is unknown."""
    do = str(data.get("do") or "")
    if do not in STEP_KINDS:
        msg = f"engine script line {number}: unknown step {do!r}"
        raise ScriptError(msg)
    used = data.get("used")
    return EngineStep(
        number=number,
        issue=_number(data, "issue"),
        attempt=_number(data, "attempt"),
        at=_step_time(data, number),
        do=do,
        patch=_words(data, "patch"),
        message=_words(data, "message"),
        text=_words(data, "text"),
        question=_words(data, "question"),
        reason=_words(data, "reason"),
        report=_words(data, "report"),
        used=used if isinstance(used, dict) else None,
        session=(_words(data, "session") or "").strip() or None,
    )


class ScriptedEngine:
    """Play a scripted engine's steps due by the clock's time (GEN-E19).

    The engine works in the delivery's working copy like any engine: an
    ``edit`` step applies its patch there, a ``commit`` step commits the
    working copy. It calls no model. The caller owns when an attempt
    started and which steps were already played; this adapter plays the
    steps of one issue's attempt that are due by ``due_by`` and were not
    played yet, in file order.
    """

    engine_name = "scripted"

    def __init__(self, script_path: str | pathlib.Path, clock: Clock) -> None:
        """Bind the engine to its script file and the program's clock."""
        self.script_path = pathlib.Path(script_path)
        self.clock = clock
        self.steps = load_steps(self.script_path)

    def steps_for(self, issue: int, attempt: int) -> list[EngineStep]:
        """The script's steps of one issue's attempt, in file order."""
        return [step for step in self.steps if step.issue == issue and step.attempt == attempt]

    def session_for(self, issue: int, attempt: int) -> str | None:
        """The id the script gives the attempt's engine session, or None when it gives none.

        The first step that names a ``session`` names it; dev-org never makes
        one up in its place (BOX-R6, DEL-R44).
        """
        return next((step.session for step in self.steps_for(issue, attempt) if step.session), None)

    def play_due(
        self,
        issue: int,
        attempt: int,
        *,
        workspace: pathlib.Path,
        played: int,
        due_by: datetime | None = None,
    ) -> list[StepResult]:
        """Play the attempt's steps due by the clock's time, from ``played`` on.

        ``due_by`` defaults to the clock's time. Returns one result per
        played step, in order, so the caller can write the log's events at
        each step's own time. An attempt with no ``end`` step among the due
        ones is left running: the caller keeps ``played`` and comes back.
        """
        now = due_by if due_by is not None else self.clock.now()
        results: list[StepResult] = []
        for step in self.steps_for(issue, attempt)[played:]:
            if step.at > now:
                break
            results.append(self._play(step, workspace))
        return results

    # -- one step -----------------------------------------------------------

    def _play(self, step: EngineStep, workspace: pathlib.Path) -> StepResult:
        """Play one step in the working copy and report what it did."""
        if step.do == "edit":
            return self._play_edit(step, workspace)
        if step.do == "commit":
            return self._play_commit(step, workspace)
        # say, ask, refuse, die and end change no file; the caller turns
        # them into the log's events from the step's own words.
        return StepResult(step=step, files=list(_patch_files(step, self.script_path)) if step.patch else [])

    def _play_edit(self, step: EngineStep, workspace: pathlib.Path) -> StepResult:
        """Apply the step's patch in the working copy."""
        if not step.patch:
            msg = f"engine script line {step.number}: an edit names no patch"
            raise ScriptError(msg)
        patch = self.script_path.parent / step.patch
        files = _patch_files(step, self.script_path)
        done = _git(["apply", str(patch)], cwd=workspace)
        if done.returncode != 0:
            msg = f"the edit's patch does not apply: {done.stderr.strip()[-200:]}"
            raise ScriptError(msg)
        return StepResult(step=step, files=files)

    def _play_commit(self, step: EngineStep, workspace: pathlib.Path) -> StepResult:
        """Commit the working copy with the step's message."""
        if not step.message:
            msg = f"engine script line {step.number}: a commit names no message"
            raise ScriptError(msg)
        added = _git(["add", "-A"], cwd=workspace)
        if added.returncode != 0:
            msg = f"git add failed: {added.stderr.strip()[-200:]}"
            raise ScriptError(msg)
        done = _git(["commit", "-m", step.message], cwd=workspace)
        if done.returncode != 0:
            msg = f"git commit failed: {done.stderr.strip()[-200:]}"
            raise ScriptError(msg)
        sha = _git(["rev-parse", "HEAD"], cwd=workspace).stdout.strip()
        subject = step.message.splitlines()[0].strip()
        changed = _git(["show", "--name-only", "--format=", "HEAD"], cwd=workspace).stdout
        files_changed = len([line for line in changed.splitlines() if line.strip()])
        return StepResult(
            step=step,
            commit=sha,
            subject=subject,
            files_changed=files_changed,
            ended=step.do == "end",
        )


def _patch_files(step: EngineStep, script_path: pathlib.Path) -> list[str]:
    """The repository paths a step's patch touches, from its diff headers."""
    if not step.patch:
        return []
    patch = script_path.parent / step.patch
    try:
        text = patch.read_text(encoding="utf-8")
    except OSError:
        msg = f"the patch named by engine script line {step.number} cannot be read: {patch}"
        raise ScriptError(msg) from None
    files: list[str] = []
    for line in text.splitlines():
        match = _DIFF_PATH.match(line)
        if match and match.group(1) == match.group(2) and match.group(1) not in files:
            files.append(match.group(1))
    return files


def _git_bin() -> str:
    """The git executable's absolute path (S607: no partial path)."""
    found = shutil.which("git")
    if not found:
        msg = "git is not installed"
        raise ScriptError(msg)
    return found


def _git(args: Sequence[str], *, cwd: pathlib.Path) -> subprocess.CompletedProcess[str]:
    """Run git in the working copy; the caller checks the result."""
    return subprocess.run(  # noqa: S603 - git with our own arguments
        [_git_bin(), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


__all__ = [
    "SCRIPT_ENV",
    "SCRIPT_SCHEMA",
    "EngineStep",
    "ScriptError",
    "ScriptedEngine",
    "StepResult",
    "load_steps",
]
