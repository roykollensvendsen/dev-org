"""dev-org's own settings, read from the two folders of DEL-R28.

DEL-R11 requires every limit to be read from the ``[limits]`` table of
``~/.config/dev-org/config.toml`` (moved by ``XDG_CONFIG_HOME``); an absent
line means the value the spec's limits table gives (DEL-E16). A limit that
is a duration is a whole number above zero followed by ``s``, ``m`` or ``h``.
A file that cannot be read, or a key or value that does not parse, starts
nothing: dev-org names the file, line and key and exits with code 1
(DEL-R11).

``dev-org``'s own files lie in two folders only (DEL-R28): the settings in
``~/.config/dev-org/`` for what the operator gave it, and
``~/.local/state/dev-org/`` for what it made. ``XDG_CONFIG_HOME`` and
``XDG_STATE_HOME`` move them when set. This module owns those two paths and
the settings file, so every folder a production run uses comes from one
place and a test moves both with its environment.

The ``[project]`` and ``[protected]`` tables belong to other slices; here
we read the limits and name the two folders. The project model is already
read by :mod:`dev_org.service` from the same file (DEL-R41).
"""

from __future__ import annotations

import os
import pathlib
import re
import tomllib
from dataclasses import dataclass, field

#: The ``[limits]`` table's keys, as the story's limits table names them.
#: Each key is read from the settings; an absent line means the default
#: (DEL-R11). The keys are stable (this page's "stable" list).
LIMIT_KEYS: tuple[str, ...] = (
    "look_every",
    "attempt_time",
    "attempts_per_issue",
    "running_at_once",
    "quiet_after",
    "local_checks_time",
    "checks_time",
)

#: The default value of every ``[limits]`` key, from the story's limits table
#: (DEL-E16). Durations are held as seconds; ``attempts_per_issue`` and
#: ``running_at_once`` are counts. A duration's default is written as the
#: seconds the spec's value means, so a reader need not re-parse it.
DEFAULT_DURATIONS: dict[str, int] = {
    "look_every": 60,
    "attempt_time": 1800,  # 30m
    "quiet_after": 600,  # 10m
    "local_checks_time": 600,  # 10m
    "checks_time": 3600,  # 60m
}

#: The counts-defaults, one per duty-named key that is not a duration.
DEFAULT_COUNTS: dict[str, int] = {
    "attempts_per_issue": 3,
    "running_at_once": 2,
}

#: The defaults as one mapping a caller can hand to :func:`limits`.
DEFAULTS: dict[str, int] = {**DEFAULT_DURATIONS, **DEFAULT_COUNTS}


class SettingsError(ValueError):
    """A settings file or a value in it that dev-org cannot use (DEL-R11).

    ``key`` and ``line`` name what failed: ``key`` is the ``[limits]`` key
    whose value does not parse, or ``None`` when the failure is the file
    itself (unreadable, or not valid TOML). ``line`` is the one-based line
    number in the file, or ``None`` when the failure gives no line.
    """

    def __init__(self, message: str, *, file: pathlib.Path, key: str | None, line: int | None) -> None:
        """Build the error naming the file, line and key (DEL-R11)."""
        super().__init__(message)
        self.file = file
        self.key = key
        self.line = line

    def report(self) -> str:
        """One line naming the file, line and key, for ``dev-org start``'s exit 1."""
        where = f"{self.file}"
        if self.line is not None:
            where = f"{where}, line {self.line}"
        if self.key is not None:
            where = f"{where}, [limits] {self.key}"
        return f"{where}: {self}"


#: The settings file under the config folder.
def config_dir() -> pathlib.Path:
    """``XDG_CONFIG_HOME``/dev-org, or ``~/.config/dev-org`` (DEL-R28)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return pathlib.Path(xdg) / "dev-org"
    home = os.environ.get("HOME")
    return pathlib.Path(home) / ".config" / "dev-org" if home else pathlib.Path(".config") / "dev-org"


def state_dir() -> pathlib.Path:
    """``XDG_STATE_HOME``/dev-org, or ``~/.local/state/dev-org`` (DEL-R28)."""
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg:
        return pathlib.Path(xdg) / "dev-org"
    home = os.environ.get("HOME")
    if home:
        return pathlib.Path(home) / ".local" / "state" / "dev-org"
    return pathlib.Path(".local") / "state" / "dev-org"


def settings_file() -> pathlib.Path:
    """The settings file: ``~/.config/dev-org/config.toml`` (DEL-E16)."""
    return config_dir() / "config.toml"


@dataclass(frozen=True)
class Limits:
    """The limits in force, read from ``[limits]`` or the defaults (DEL-R11).

    Durations are seconds (an integer); counts are integers. ``configured``
    names the keys the settings file set, so a caller that wants to know
    which lines were the operator's own can.
    """

    look_every_s: int = 60
    attempt_time_s: int = 1800
    attempts_per_issue: int = 3
    running_at_once: int = 2
    quiet_after_s: int = 600
    local_checks_time_s: int = 600
    checks_time_s: int = 3600
    configured: frozenset[str] = field(default_factory=frozenset)


def _read_toml(path: pathlib.Path) -> dict[str, object] | SettingsError:
    """Read and parse the settings file; the whole file on failure."""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        # No settings file yet is not "cannot be read": a fresh install has
        # none, and every line means its default (DEL-R11).
        return {}
    except PermissionError as error:
        return _whole_file_error(f"{path} cannot be read: {error}", file=path)
    except OSError as error:
        return _whole_file_error(f"{path} cannot be read: {error}", file=path)
    except tomllib.TOMLDecodeError as error:
        return _whole_file_error(f"config.toml does not parse: {error}", file=path)
    return dict(data)


def _whole_file_error(message: str, *, file: pathlib.Path) -> SettingsError:
    """A SettingsError whose fault is the file, with no single key."""
    return SettingsError(message, file=file, key=None, line=None)


def _duration_done(message: str, *, file: pathlib.Path, line: int | None, key: str) -> SettingsError:
    """A SettingsError for one bad duration value (DEL-R11)."""
    return SettingsError(message, file=file, key=key, line=line)


_DURATION_RE = None


def _parse_duration(value: object, *, file: pathlib.Path, line: int | None, key: str) -> int | SettingsError:
    """One duration string to seconds; the SettingsError when it does not parse.

    DEL-R11: a duration is a whole number above zero followed by ``s``,
    ``m`` or ``h``. The unit letter is the whole of the suffix; ``90s``,
    ``30m`` and ``1h`` are valid, ``1.5s``, ``0s`` and ``10`` are not.
    """
    if not isinstance(value, str):
        return _duration_done(
            f'[limits] {key} must be a duration like "10m", not {value!r}', file=file, line=line, key=key
        )
    match = re.fullmatch(r"(?P<number>[1-9][0-9]*)(?P<unit>[smh])", value.strip())
    if match is None:
        return _duration_done(
            f'[limits] {key} must be a whole number above zero followed by s, m or h; "{value}" is not',
            file=file,
            line=line,
            key=key,
        )
    return int(match.group("number")) * {"s": 1, "m": 60, "h": 3600}[match.group("unit")]


def limits(path: pathlib.Path | None = None) -> Limits:
    """The limits in force (DEL-R11): the ``[limits]`` table, or the defaults.

    ``path`` lets a caller read from a specific settings file; when absent the
    settings file under ``~/.config/dev-org`` (moved by ``XDG_CONFIG_HOME``)
    is read. An absent file returns the defaults; an unreadable or unparseable
    file, or a key whose value does not parse, raises :class:`SettingsError`
    naming the file, line and key.
    """
    target = path if path is not None else settings_file()
    data = _read_toml(target)
    if isinstance(data, SettingsError):
        raise data
    table = data.get("limits")
    if table is None:
        return Limits()
    if isinstance(table, dict):
        raw: dict[str, object] = dict(table)
    else:
        raise SettingsError(
            f"[limits] must be a table, not {table!r}",
            file=target,
            key=None,
            line=None,
        )
    seconds = dict(DEFAULT_DURATIONS)
    counts = dict(DEFAULT_COUNTS)
    configured: set[str] = set()
    for key in LIMIT_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key in DEFAULT_COUNTS:
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                counts[key] = value
                configured.add(key)
            else:
                raise SettingsError(
                    f"[limits] {key} must be a whole number above zero, not {value!r}",
                    file=target,
                    line=_line_of(target, key),
                    key=key,
                )
        else:
            parsed = _parse_duration(value, file=target, line=_line_of(target, key), key=key)
            if isinstance(parsed, SettingsError):
                raise parsed
            seconds[key] = parsed
            configured.add(key)
    return Limits(
        look_every_s=seconds["look_every"],
        attempt_time_s=seconds["attempt_time"],
        attempts_per_issue=counts["attempts_per_issue"],
        running_at_once=counts["running_at_once"],
        quiet_after_s=seconds["quiet_after"],
        local_checks_time_s=seconds["local_checks_time"],
        checks_time_s=seconds["checks_time"],
        configured=frozenset(configured),
    )


def _line_of(path: pathlib.Path, key: str) -> int | None:
    """The 1-based line of ``[limits] <key> = ...``, when the file can be read."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    table_found = False
    for index, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("["):
            table_found = stripped == "[limits]"
            continue
        if table_found and _line_key(stripped) == key:
            return index
    return None


def _line_key(line: str) -> str:
    """The key of a ``<key> = <value>`` line before any ``=``, else empty."""
    head = line.split("=", 1)[0].strip()
    # A TOML key may be bare or quoted; we only need the bare names we read.
    return head.strip('"').strip("'")
