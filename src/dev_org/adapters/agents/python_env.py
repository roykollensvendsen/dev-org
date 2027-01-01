"""The Python environment an engine session starts in (issue #1311).

On 16 December every engine began with the operator's ``VIRTUAL_ENV`` and
its ``.venv/bin`` first on ``PATH``: uv suggested ``--active``, which installs
into the operator's environment, and once the live loop briefly ran one
delivery's code. Both engine adapters pass their environment through
:func:`scrub_python_env`, so an engine runs its attempt's own code and never
the operator's.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The variable a Python virtual environment's activation sets.
VIRTUAL_ENV = "VIRTUAL_ENV"


def _checkout_of(folder: Path) -> Path | None:
    """The project checkout ``folder`` belongs to, or None when it is not one."""
    for candidate in (folder, *folder.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return None


def operator_roots(environ: Mapping[str, str]) -> list[Path]:
    """The folders of the operator's Python environment that an engine must not see.

    The active ``VIRTUAL_ENV`` and the checkout around it, and the checkout this
    running dev-org was installed from. Only a folder holding a project counts
    as a checkout, so a home folder is never taken for one.
    """
    roots: list[Path] = []
    venv = environ.get(VIRTUAL_ENV)
    if venv:
        roots.append(Path(venv))
        checkout = _checkout_of(Path(venv).parent)
        if checkout is not None:
            roots.append(checkout)
    own = _checkout_of(Path(__file__).resolve().parent)
    if own is not None:
        roots.append(own)
    return roots


def _inside(entry: str, roots: list[Path]) -> bool:
    path = Path(entry)
    return any(path == root or root in path.parents for root in roots)


def engine_path(path: str, *, workspace: str | None, roots: list[Path]) -> str:
    """``path`` without the operator's folders, led by the attempt's own ``.venv/bin``."""
    entries = [entry for entry in path.split(os.pathsep) if entry and not _inside(entry, roots)]
    if workspace:
        own = Path(workspace) / ".venv" / "bin"
        if own.is_dir():
            entries = [str(own), *(entry for entry in entries if entry != str(own))]
    return os.pathsep.join(entries)


def scrub_python_env(
    env: dict[str, str],
    workspace: str | None,
    *,
    environ: Mapping[str, str] | None = None,
    blank: bool = False,
) -> dict[str, str]:
    """``env`` made safe to hand an engine: no operator ``VIRTUAL_ENV`` or ``PATH`` entry.

    ``environ`` is the environment the engine would otherwise inherit (this
    process's by default). ``blank`` is for an engine SDK that merges its
    caller's whole environment underneath ``env`` and cannot drop a key: there
    ``VIRTUAL_ENV`` is set empty, which uv and Python treat as unset.
    """
    inherited = os.environ if environ is None else environ
    roots = operator_roots({**inherited, **env})
    env["PATH"] = engine_path(env.get("PATH", inherited.get("PATH", "")), workspace=workspace, roots=roots)
    env.pop(VIRTUAL_ENV, None)
    if blank:
        env[VIRTUAL_ENV] = ""
    return env
