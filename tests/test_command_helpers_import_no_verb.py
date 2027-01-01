"""The shared command helpers import no verb, and the stats verb no view (issue #6435).

The folder plan of ADR-DEV-047 lets a module import sideways only a domain
earlier than its own. The dry run and the quality refresh are helpers of the
command line that the verbs share, so they import no verb; the stats verb
reads its series from beside itself, never from the terminal view. The
module edges are read the way ``dev-org quality --json`` reads them.
"""

from __future__ import annotations

from pathlib import Path

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile

SOURCE = Path(__file__).resolve().parents[1] / "src" / "dev_org"

#: Per module, the modules ``dev-org quality --json`` must show no edge to.
REFUSED = {
    "entries.cli.dry_run": ("entries.commands.deliver.deliver_guard", "entries.commands.wiring"),
    "entries.cli.quality_refresh": ("entries.commands.quality",),
    "entries.commands.stats": ("entries.tui",),
    "entries.commands.stats.stats_series": ("entries.tui",),
}


def _edges_of(module: str) -> set[str]:
    """The modules ``module`` has an edge to, as the quality measure names them."""
    profile = quality_profile.CLEAN
    adapter = PythonAdapter()
    paths = adapter.files(SOURCE)
    known = {quality.module_of(p.relative_to(SOURCE), profile) for p in paths}
    path = SOURCE / (module.replace(".", "/") + ".py")
    if not path.is_file():
        # A verb with helpers of its own is a package, whose module is its ``__init__.py``.
        path = path.with_suffix("") / "__init__.py"
    imports = adapter.read(SOURCE, path).imports or ()
    targets = (quality.target_module(name, known, profile) for name in imports)
    return {target for target in targets if target and target != module}


def test_the_shared_helpers_and_the_stats_verb_hold_no_refused_edge() -> None:
    found = {module: tuple(sorted(_edges_of(module) & set(refused))) for module, refused in REFUSED.items()}
    assert found == dict.fromkeys(REFUSED, ())
    assert "entries.commands.stats.stats_series" in _edges_of("entries.commands.stats"), (
        "the stats verb reads its series"
    )
