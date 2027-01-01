"""The ratchet and an old import that turns into a small SDP break (issue #5486).

Removing an import shifts the instability of the modules around it, so an
import main already had can turn into a break of the stable-dependencies rule
although the change never touched it. Below ``CLEAR_SDP`` such a break is
allowed and named; from that gap on, or on a new import, it is refused.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality.tests.test_quality_ratchet import (
    ALLOWED_SDP,
    ROOT,
    SCOPE,
    SIMPLE,
    _commit,
    _git,
    _system,
    _system_refusal,
    base_of,
    measure_at,
    repo,
    sdp_allowed,
    sdp_rise,
)

if TYPE_CHECKING:
    import pathlib

__all__ = ["repo"]

#: ``core.a``, used by ``core.c`` and ``core.d``, imports ``core.x`` and ``core.b``, which imports
#: ``core.y``. Both ``a`` and ``b`` have instability 0.5, so ``a -> b`` is no break yet.
SHARED = {
    "core/x.py": SIMPLE,
    "core/y.py": SIMPLE,
    "core/b.py": "from dev_org.core import y\n",
    "core/c.py": "from dev_org.core import a\n",
    "core/d.py": "from dev_org.core import a\n",
}


def test_an_old_import_turning_into_a_small_break_is_allowed_and_named(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    a = "from dev_org.core import b\nfrom dev_org.core import x\n"
    _commit(repo, {**SHARED, "core/a.py": a}, "main: a imports b and x, no break")
    _git(repo, "checkout", "-q", "-b", "decouple")
    _commit(repo, {"core/a.py": "from dev_org.core import b\n"}, "a no longer imports x")
    with pytest.warns(UserWarning, match=ALLOWED_SDP) as said:
        _system(repo, tmp_path)
    shown = str(said[0].message)
    assert "allowed break: core.a (instability 0.33) imports core.b (instability 0.5)" in shown


def test_an_old_import_turning_into_a_clear_break_is_still_refused(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    a = "from dev_org.core import b\nfrom dev_org.core import x\nfrom dev_org.core import z\n"
    users = {"core/e.py": "from dev_org.core import a\n", "core/z.py": SIMPLE}
    _commit(repo, {**SHARED, **users, "core/a.py": a}, "main: a imports b, x and z, no break")
    _git(repo, "checkout", "-q", "-b", "decouple")
    _commit(repo, {"core/a.py": "from dev_org.core import b\n"}, "a no longer imports x or z")
    message = _system_refusal(repo, tmp_path)
    assert "new break: core.a (instability 0.25) imports core.b (instability 0.5)" in message


def test_the_module_map_states_when_an_old_import_may_become_a_small_break() -> None:
    note = (ROOT / "docs/design/module-map.md").read_text(encoding="utf-8")
    section = note.split("The quality ratchet (issue #1651", 1)[1].split("\n## ", 1)[0]
    assert "`CLEAR_SDP` (0.25)" in section
    assert "allowed break:" in section
    assert "`module_edges`" in section


def test_a_module_split_off_keeps_its_importers_old_import_as_a_small_break(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Issue #5511: ``n``, split off from ``a``, imports ``b`` as ``a`` did on main."""
    shared = {
        "core/y.py": SIMPLE,
        "core/w.py": SIMPLE,
        "core/b.py": "from dev_org.core import w\nfrom dev_org.core import y\n",
        "core/c.py": "from dev_org.core import a\n",
    }
    _commit(repo, {**shared, "core/a.py": "from dev_org.core import b\n"}, "main: a imports b")
    _git(repo, "checkout", "-q", "-b", "split")
    _commit(
        repo, {"core/a.py": "from dev_org.core import n\n", "core/n.py": "from dev_org.core import b\n"}, "n"
    )
    # The split adds a module and a hop, so this small tree's propagation cost rises (issue #5547);
    # only the SDP part of the system check is tried here.
    base = base_of(repo, ("main",))
    assert base
    old = measure_at(repo, base, tmp_path / "base")
    new = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    assert sdp_rise(old, new) == []
    allowed = "  allowed break: core.n (instability 0.5) imports core.b (instability 0.67)"
    assert allowed in sdp_allowed(old, new)
