"""The operator's settings: the settings file, keys, delivery pin and limits.

Every read of the operator's own settings folder lives here (issue #1038,
slice S1 of the module map): the ``[project]`` and ``[claude_code]`` tables,
the ``[limits]`` table, the ``keys.env`` lines, and the delivery pin. The
service and the commands import these; choosing an engine stays with them.
"""

from __future__ import annotations

import pathlib
import re
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms
from dev_org.foundation.state.trace_file import append_record
from dev_org.model.machines.places import Limits, LimitsError, parse_limits

if TYPE_CHECKING:
    from collections.abc import Callable

#: dev-org's own config, where the GitHub App id and the repo live. It is the
#: one config folder of DEL-R28 (``forms.config_dir``), so ``XDG_CONFIG_HOME``
#: and ``DEVORG_CONFIG_DIR`` move it in a subprocess exactly as they move
#: everything else (#647): a delivery attempt's checks and engine resolve it
#: to the attempt's own sandbox, never the operator's folder.
CONFIG_DIR = forms.config_dir()
KEYS_FILE = CONFIG_DIR / "keys.env"
PEM_FILE = CONFIG_DIR / "dev-org-app.pem"
#: The project settings (DEL-E16): ``[project]`` names the engine, model and
#: node every attempt runs with. The model there is the one a delivery uses;
#: there is no fallback to the engine's own default (DEL-R41).
PROJECT_SETTINGS_FILE = CONFIG_DIR / "config.toml"

#: The operator's delivery pin (t-GH-852): the commit of dev-org's *own* code
#: the deliveries run, beside the newest ``main``. It is the known-good version
#: a merge must prove itself against before the rig adopts it (ADR-DEV-034).
#: It lives in the operator's settings folder as its own small file (a bare SHA,
#: one line), so writing the pin never risks a torn ``config.toml`` and the
#: night watch can read and write it from bash as easily as the loop reads it
#: from Python. An absent or empty file means "no pin": the running checkout's
#: own HEAD is the version (the behaviour before this change).
PIN_FILE = CONFIG_DIR / "pin"


def read_key(name: str) -> str | None:
    """One ``NAME=value`` line from dev-org's own keys file."""
    try:
        for line in KEYS_FILE.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def project_settings() -> dict[str, object]:
    """The ``[project]`` table of the project settings, or empty.

    DEL-E16 fixes ``~/.config/dev-org/config.toml`` as the place, with
    ``engine`` and ``model`` required and ``node`` meaning ``local`` when
    absent. A missing or unreadable file yields nothing, and the caller
    decides whether that is a refusal (a delivery needs a model) or
    acceptable (an observation that has nothing to show).
    """
    try:
        with PROJECT_SETTINGS_FILE.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return {}
    project = data.get("project")
    return dict(project) if isinstance(project, dict) else {}


def pinned_code() -> str | None:
    """The pinned dev-org commit the deliveries run, or None when unpinned (t-GH-852).

    Reads the operator's ``pin`` file (a bare commit SHA, one line). An absent,
    empty, or unreadable file yields ``None``: the caller then treats the
    running checkout's own HEAD as the version, which is the behaviour the pin
    replaces. The value is returned verbatim; validating that it exists on the
    remote is the night watch's job, never a guess here.
    """
    try:
        value = PIN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def write_pinned_code(sha: str) -> None:
    """Record ``sha`` as the delivery pin, atomically (t-GH-852).

    The night watch calls this after a trial delivery on the new commit opened
    a pull request whose checks passed. The write is atomic (temp file then
    rename) so a crash mid-write never leaves a half line the loop or the watch
    reads as a bad pin. The parent folder is created on demand.
    """
    PIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = PIN_FILE.with_suffix(PIN_FILE.suffix + ".tmp")
    temporary.write_text(sha + "\n", encoding="utf-8")
    temporary.replace(PIN_FILE)


def pin_decision(pinned: str | None, main: str | None, tried: str | None) -> str:
    """The pin action for one night-watch round, as a literal (t-GH-852).

    The pure core of the pin rules (ADR-DEV-034); the tests and the night watch
    both run it, so they cannot drift. Returns one of:

    - ``"on_pin"`` — ``main`` equals the pinned version, or there is nothing to
      compare against; the rig already runs the known-good code, do nothing.
    - ``"trial"`` — ``main`` is newer than the pin and was not already tried;
      run one trial delivery on it.
    - ``"keep"`` — a trial on exactly this ``main`` already failed; keep the
      old pin and wait for the next change to ``main`` (never loop on the same
      commit).
    """
    if not pinned or not main:
        # A missing pin or main leaves the current checkpoint as the version;
        # nothing new forces a trial (unpinned rigs keep their old behaviour).
        return "keep"
    if main == pinned:
        return "on_pin"
    if tried == main:
        return "keep"
    return "trial"


def pin_trial_reason(pinned: str | None, main: str | None, outcome: str) -> str:
    """A plain-English reason a trial delivery ended, for the trace (t-GH-852).

    ``outcome`` is ``"passed"`` or ``"failed"``; a failed trial must say why so
    the trace and the morning report carry the reason (AC3). Purely descriptive:
    the decision about what to do next belongs to :func:`pin_decision`, never
    to the wording here.
    """
    old = pinned or "an unknown pinned commit"
    new = main or "an unknown newer commit"
    if outcome == "passed":
        return f"trial delivery on {new} passed its checks; the delivery pin moves from {old}"
    return f"trial delivery on {new} failed; keeping the delivery pin on {old}"


def journal_pin_event(event_type: str, payload: dict[str, object]) -> None:
    """Append one pin event to the follow trace, best-effort (t-GH-852).

    A trial outcome (and why it failed) and a pin move land on the same
    ``follow.jsonl`` the loop and deliveries write, so the tilsyn and the
    morning report can say which dev-org version the rig adopted or refused.
    Like every observation write (A28), a write failure never raises: the
    pin's own files are the source of truth, the trace only reports them.
    """
    record: dict[str, object] = {
        "event_type": event_type,
        "task_id": "",
        "title": "delivery pin",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    try:
        append_record(CONFIG_DIR / "follow.jsonl", record)
    except OSError:
        return


def load_limits() -> Limits:
    """Read the ``[limits]`` table into concrete :class:`Limits`.

    DEL-R11: every limit lives in the ``[limits]`` table of the settings file,
    an absent line keeps the documented default, and a file that cannot be
    read, an unknown key or a value that does not parse starts nothing. This
    seam owns the read (the composition root's job, ADR-DEV-012) and hands the
    text to the pure :func:`dev_org.core.board.loop.limits.parse_limits`; an error names
    the file, line and key and propagates as :class:`LimitsError` for the
    caller to print and exit 1.

    A settings file that is *absent* is not a refusal: with no file there is
    no ``[limits]`` table, so every line keeps its default (DEL-R11's absent
    line). A file that exists but cannot be read — permissions, a directory —
    is a :class:`LimitsError`, exactly AC2's "a file that cannot be read".
    """
    try:
        text = PROJECT_SETTINGS_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return parse_limits("", file=str(PROJECT_SETTINGS_FILE))
    except OSError as error:
        key = "the settings file"
        reason = f"cannot be read: {error}"
        raise LimitsError(key, reason, file=str(PROJECT_SETTINGS_FILE)) from error
    return parse_limits(text, file=str(PROJECT_SETTINGS_FILE))


def scratch_dir() -> pathlib.Path:
    """The work folder each delivery attempt keeps its scratch in (t-GH-823).

    The ``[project] scratch_dir`` line of the settings names it; without one,
    the default is the state folder's ``work/scratch`` of
    :func:`dev_org.foundation.state.forms.scratch_dir`. Either way it is on disk, never
    in ``/tmp`` (which lives in memory on the rig and filled up on 14
    December, breaking every delivery's local checks). The composition root
    owns the read; the folder is passed to whoever makes an attempt's engine
    or checks so they never pick a temporary folder of their own.
    """
    raw = project_settings().get("scratch_dir")
    if isinstance(raw, str) and raw.strip():
        return pathlib.Path(raw).expanduser()
    return forms.scratch_dir()


def engine_model() -> str | None:
    """The model the project settings name, or None (DEL-R41).

    The ``[project] model`` line is the model every attempt runs with.
    There is deliberately no fallback to the engine's own default: a
    delivery with no model is refused before a session starts, because a
    silent fallback hides which model spent the money and which one failed.
    """
    model = project_settings().get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    return None


def platform_key_name(model: str | None) -> str | None:
    """The engine platform key's name in keys.env, from a model's provider.

    A model names its engine platform as the part before the first ``/``:
    ``engy/deepseek-v4-flash-0731`` reads the ``ENGY_API_KEY`` line of
    dev-org's own ``keys.env`` (ADR-DEV-039, the convention Roy's projects
    already use for ``CHUTES_API_KEY``, ``TARGON_API_KEY`` and
    ``ENGY_API_KEY``). A model with no provider (``deepseek-v4-flash``)
    names no key, so the delivery is refused rather than left to fall back
    to an ambient credential.
    """
    if not model or "/" not in model:
        return None
    provider, _, _ = model.partition("/")
    provider = provider.strip()
    if not provider:
        return None
    token = re.sub(r"[^A-Za-z0-9]+", "_", provider).upper()
    return f"{token}_API_KEY"


@dataclass(frozen=True)
class EngineKey:
    """The settings' engine platform key, or the finding when it is not usable.

    ``name`` is the key's name in ``keys.env`` (for example ``ENGY_API_KEY``);
    ``value`` is the key itself, or None when it is not usable; ``reason``
    says why it is not usable (``missing``, ``empty``, ``unreadable``, or the
    model naming no platform) and is None when the key is in place. The value
    is never printed or logged: a row or refusal names the key's name and its
    file, never its value (CLI-R24).
    """

    name: str
    value: str | None = None
    reason: str | None = None


def resolve_engine_key(model: str | None) -> EngineKey | None:
    """The settings' engine platform key for a model, or None when unnamed.

    None when the model names no provider: there is no key to name, and the
    model's own finding owns that (DEL-R41). Otherwise an :class:`EngineKey`
    whose ``value`` is set when the key is usable and whose ``reason`` names
    why it is not when it is not. The file is dev-org's own ``keys.env``, so
    a delivery never depends on the ambient environment or on opencode's
    ``auth.json`` (ADR-DEV-039, t-GH-436).
    """
    name = platform_key_name(model)
    if name is None:
        return None
    try:
        lines = KEYS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        return EngineKey(name=name, reason=f"{KEYS_FILE} cannot be read: {error}")
    for line in lines:
        if line.startswith(f"{name}="):
            value = line.split("=", 1)[1].strip()
            if value:
                return EngineKey(name=name, value=value)
            return EngineKey(name=name, reason=f"{name} is empty in {KEYS_FILE}")
    return EngineKey(name=name, reason=f"{name} is missing from {KEYS_FILE}")


def claude_code_settings() -> dict[str, object]:
    """The [claude_code] table of the project settings, or empty.

    DEL-E16's place, ~/.config/dev-org/config.toml, names the Claude Code
    delivery's own settings: budget_per_window, the dollars the operator's
    subscription may spend in one five-hour window (t-GH-284, AC2). A missing
    or unreadable file, or a value that is not a positive number, yields no
    budget, so Claude Code runs without a cap, as the settings allow.
    """
    try:
        with PROJECT_SETTINGS_FILE.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return {}
    section = data.get("claude_code")
    return dict(section) if isinstance(section, dict) else {}


def settings_table(name: str) -> dict[str, object]:
    """One named table of the project settings, such as ``[lanes]``, or empty (issue #2545)."""
    try:
        with PROJECT_SETTINGS_FILE.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return {}
    section = data.get(name)
    return dict(section) if isinstance(section, dict) else {}


#: A ``[project]`` or ``[[project]]`` header line of the settings file (issue #6452).
_PROJECT_HEADER = re.compile(r"^\s*\[\[?\s*project\s*\]\]?\s*(#.*)?$")


def project_entries() -> int:
    """How many project tables the settings file names, 0 when it is missing (DEL-R9, issue #6452).

    The header lines are counted, not the parsed file: two ``[project]``
    tables do not parse at all, and a ``[[project]]`` list parses as no table,
    so only the lines tell the caller that a second project was named.
    """
    try:
        text = PROJECT_SETTINGS_FILE.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return 0
    return sum(1 for line in text.splitlines() if _PROJECT_HEADER.match(line))


#: Codex's attempts per day when ``[codex] daily_attempts`` names none (issue #5077).
DEFAULT_CODEX_DAILY_ATTEMPTS = 20


def codex_daily_attempts() -> int:
    """The ``[codex]`` table's ``daily_attempts`` cap, or 20; a value below zero counts as zero."""
    value = settings_table("codex").get("daily_attempts")
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_CODEX_DAILY_ATTEMPTS
    return max(value, 0)


def project_check_commands(repo: str) -> tuple[str, ...]:
    """The check commands one repository names in ``[checks."owner/repo"]``, or empty (issue #3155).

    A second project, such as a Rust one, runs its own checks (``cargo test``)
    instead of dev-org's. Empty means the repository names none; the caller
    then keeps dev-org's own check. A list holding anything but text is ignored.
    """
    entry = settings_table("checks").get(repo)
    commands = entry.get("commands") if isinstance(entry, dict) else None
    if not isinstance(commands, list) or not all(isinstance(item, str) for item in commands):
        return ()
    return tuple(item for item in commands if item.strip())


#: dev-org's own repository, whose screens are listed below when the settings name none.
OWN_REPO = "roykollensvendsen/dev-org"
#: The module that draws a command's printed text; named whole so the wiring check sees it is used.
TEXTSHOT_MODULE = "dev_org.adapters.gateway.pr_shots.textshot"
#: Draw what ``dev-org <command>`` prints as a terminal picture at ``{out}``.
_TEXTSHOT = (
    "uv run --all-extras dev-org {0} 2>&1"
    " | uv run --all-extras python -m " + TEXTSHOT_MODULE + " {{out}} 'dev-org {0}'"
)
#: The screens dev-org's own users see (issue #5718): the terminal view and two commands' text.
OWN_SCREENS: tuple[dict[str, object], ...] = (
    {
        "name": "terminal view",
        "files": ["src/dev_org/entries/tui/"],
        "command": "uv run --all-extras python -m dev_org.entries.tui.shots {out}",
    },
    {
        "name": "dev-org status",
        "files": ["src/dev_org/entries/commands/status/", "src/dev_org/core/board/issues/status_door.py"],
        "command": _TEXTSHOT.format("status"),
    },
    {
        "name": "dev-org quality",
        "files": [
            "src/dev_org/entries/commands/quality/__init__.py",
            "src/dev_org/core/observe/quality/quality/",
        ],
        "command": _TEXTSHOT.format("quality"),
    },
)


def project_screens(repo: str) -> tuple[dict[str, object], ...]:
    """The screens one repository lists in ``[[screens."owner/repo"]]``, or dev-org's own (issue #5718).

    Each entry names a screen, the files that change it, and a command that
    writes its picture to ``{out}``. A repository that lists none has none,
    except dev-org itself, whose own list is :data:`OWN_SCREENS`.
    """
    entries = settings_table("screens").get(repo)
    if isinstance(entries, list):
        return tuple(dict(entry) for entry in entries if isinstance(entry, dict))
    return OWN_SCREENS if repo == OWN_REPO else ()


def claude_code_budget() -> float | None:
    """The claude_code budget_per_window cap, or None when not named.

    A positive number caps each five-hour window's spend in dollars; anything
    else is no cap. The adapter enforces the cap from its own spend ledger, so
    a delivery refuses once the window's recorded cost reaches the budget.
    """
    value = claude_code_settings().get("budget_per_window")
    # A setting value may be a number or a numeric string; anything else is no cap.
    if not isinstance(value, (str, int, float)):
        return None
    try:
        amount = float(value)
    except ValueError:
        return None
    return amount if amount > 0 else None


def claude_spend_ledger() -> pathlib.Path:
    """Where the Claude Code window spend is recorded, for the settings' cap.

    Lives in the shared state folder of DEL-R28, not the config folder: a
    spend record is durable state, and an operator who backs up or moves the
    two folders carries the window history too. Each delivery's own cost is
    kept, so the next delivery in the same window can refuse when the cap is
    reached.
    """
    return forms.state_dir() / "claude-code-spend.log"


def pin_startup_line(checkout_head: Callable[[], str | None]) -> str:
    """The line the loop names at start: which dev-org version it runs (t-GH-852).

    The pinned commit, or the running checkout's own HEAD when unpinned, as a
    short sha so a human at the console can check the loop is on the code it
    should run (AC1: the loop names the pinned version when it starts).

    The caller passes ``checkout_head``, which names the running checkout's
    short HEAD or None, because finding the checkout is not a settings read.
    """
    pinned = pinned_code()
    if pinned:
        return pinned[:12]
    head = checkout_head()
    return head or "unknown-unpinned"
