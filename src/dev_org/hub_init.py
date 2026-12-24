"""Set up one project hub in a folder the owner chooses (t-GH-911).

Kept out of the service module, which may not grow (MOD-R5).
"""

from __future__ import annotations

import pathlib


def hub_init(
    hub_dir: str | pathlib.Path, *, project: str, engine: str, model: str, log_copy: str = ""
) -> int:
    """Set up one project hub in a folder the owner chooses, and exit.

    A hub is one loop that serves exactly one project and has its own log
    (DEL-R60, ADR-DEV-030). This slice gives the hub its own two dev-org
    folders of DEL-R28 inside ``hub_dir``: the settings in
    ``hub_dir/config/config.toml`` hold the ``[project]`` table (the keys of
    DEL-E16) naming the repository, the engine and the model, and
    ``hub_dir/state/log`` is where the hub's own log events land. The two
    settings this prints (``DEVORG_CONFIG_DIR`` and ``DEVORG_STATE_DIR``) are
    what point a dev-org at the hub. A folder that already holds a hub refuses
    a second project (DEL-R9): the run changes nothing, names the
    ``repository`` setting that already holds the project, and exits 1.
    A ``log_copy`` folder is written as ``[log] copy``, so every append to
    the hub's log is also copied there (DEL-R60, issue #782).
    """
    root = pathlib.Path(hub_dir).expanduser()
    config_dir = root / "config"
    state_dir = root / "state"
    config_file = config_dir / "config.toml"

    if config_file.exists():
        print(f"dev-org init: {root} already holds a hub")  # noqa: T201
        print("  why:  the [project] repository setting is already filled")  # noqa: T201
        print("  next: choose another folder, or read config/config.toml in it")  # noqa: T201
        return 1

    config_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "log").mkdir(parents=True, exist_ok=True)
    config_file.write_text(
        "[project]\n"
        f"repository = {_toml_value(project)}\n"
        f"engine = {_toml_value(engine)}\n"
        f"model = {_toml_value(model)}\n" + _log_table(log_copy),
        encoding="utf-8",
    )
    print(f"DEVORG_CONFIG_DIR={config_dir}")  # noqa: T201
    print(f"DEVORG_STATE_DIR={state_dir}")  # noqa: T201
    return 0


def _log_table(log_copy: str) -> str:
    """The ``[log]`` table naming the copy folder, or nothing when none is given."""
    if not log_copy.strip():
        return ""
    copy = pathlib.Path(log_copy.strip()).expanduser()
    return f"\n[log]\ncopy = {_toml_value(str(copy))}\n"


def _toml_value(value: str) -> str:
    """One value written as a TOML string literal."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
