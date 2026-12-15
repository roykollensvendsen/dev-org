"""The operator's settings, keys, delivery pin and limits (issue #1038).

Every command reads the operator's own settings through this module: the
``[project]`` table of the settings file, one line of the keys file, the
delivery pin, and the ``[limits]`` table. It moved here from the service so
the settings have one owner (slice S1 of the module map, ADR-DEV-036); the
service imports these names back so its callers keep working.

The folder paths are read from this module's globals at call time, so a test
that moves the operator's folder points these names at its own folder.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

from dev_org.core.limits import Limits, LimitsError
from dev_org.core.limits import parse_limits as limits_parse_limits
from dev_org.state import forms

if TYPE_CHECKING:
    import argparse

__all__ = [
    "CONFIG_DIR",
    "KEYS_FILE",
    "PEM_FILE",
    "PIN_FILE",
    "PROJECT_SETTINGS_FILE",
    "_engine_model",
    "_engine_setting",
    "_load_limits",
    "_pin_decision",
    "_pin_trial_reason",
    "_pinned_code",
    "_project_settings",
    "_read_key",
    "_write_pinned_code",
]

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


def _read_key(name: str) -> str | None:
    """One ``NAME=value`` line from dev-org's own keys file."""
    try:
        for line in KEYS_FILE.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def _project_settings() -> dict[str, object]:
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


def _pinned_code() -> str | None:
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


def _write_pinned_code(sha: str) -> None:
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


def _pin_decision(pinned: str | None, main: str | None, tried: str | None) -> str:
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


def _pin_trial_reason(pinned: str | None, main: str | None, outcome: str) -> str:
    """A plain-English reason a trial delivery ended, for the trace (t-GH-852).

    ``outcome`` is ``"passed"`` or ``"failed"``; a failed trial must say why so
    the trace and the morning report carry the reason (AC3). Purely descriptive:
    the decision about what to do next belongs to :func:`_pin_decision`, never
    to the wording here.
    """
    old = pinned or "an unknown pinned commit"
    new = main or "an unknown newer commit"
    if outcome == "passed":
        return f"trial delivery on {new} passed its checks; the delivery pin moves from {old}"
    return f"trial delivery on {new} failed; keeping the delivery pin on {old}"


def _load_limits() -> Limits:
    """Read the ``[limits]`` table into concrete :class:`Limits`.

    DEL-R11: every limit lives in the ``[limits]`` table of the settings file,
    an absent line keeps the documented default, and a file that cannot be
    read, an unknown key or a value that does not parse starts nothing. This
    seam owns the read (the composition root's job, ADR-DEV-012) and hands the
    text to the pure :func:`dev_org.core.limits.parse_limits`; an error names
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
        return limits_parse_limits("", file=str(PROJECT_SETTINGS_FILE))
    except OSError as error:
        key = "the settings file"
        reason = f"cannot be read: {error}"
        raise LimitsError(key, reason, file=str(PROJECT_SETTINGS_FILE)) from error
    return limits_parse_limits(text, file=str(PROJECT_SETTINGS_FILE))


def _engine_model() -> str | None:
    """The model the project settings name, or None (DEL-R41).

    The ``[project] model`` line is the model every attempt runs with.
    There is deliberately no fallback to the engine's own default: a
    delivery with no model is refused before a session starts, because a
    silent fallback hides which model spent the money and which one failed.
    """
    model = _project_settings().get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    return None


def _engine_setting(args: argparse.Namespace) -> str:
    """The engine a one-shot delivery runs on: ``--engine`` or the default.

    ``--engine`` overrides the engine for one run only; ``opencode`` is the
    default, so a delivery that names nothing keeps today's behaviour. An
    unknown value is refused where the delivery validates it, never silently
    falls back to OpenCode.
    """
    return getattr(args, "engine", "opencode") or "opencode"
