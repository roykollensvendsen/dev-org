"""The one door the quality commands reach the quality area through (issue #3916).

``dev-org quality``, ``dev-org move`` and the idle lane's refill wiring used to
import fifteen submodules of :mod:`dev_org.core.observe.quality.quality` between them, so any
rename inside that package reached into three commands (epic #3322). They
now import only this door, which offers the functions they call and no
others. Each function looks its target up when it is called, so a test that
replaces a function in the quality package still reaches the command.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import deliveries as _deliveries
from dev_org.core.observe.quality.quality import delivery_effect as _effect
from dev_org.core.observe.quality.quality import edges as _edges
from dev_org.core.observe.quality.quality import groom as _groom
from dev_org.core.observe.quality.quality import history as _history
from dev_org.core.observe.quality.quality import jobs as _jobs
from dev_org.core.observe.quality.quality import measure as _measure
from dev_org.core.observe.quality.quality import module_folders as _module_folders
from dev_org.core.observe.quality.quality import moved_upward as _moved_upward
from dev_org.core.observe.quality.quality import profile as _profile
from dev_org.core.observe.quality.quality import project_store as _project_store
from dev_org.core.observe.quality.quality import self_reviews as _self_reviews
from dev_org.core.observe.quality.quality import stability as _stability
from dev_org.core.observe.quality.quality import sublevels as _sublevels
from dev_org.core.observe.quality.quality import trial as _trial
from dev_org.core.observe.quality.quality.jobs import CHANGE_DAYS, JobInputs
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime
    from pathlib import Path

    from dev_org.model.contracts.adapter_contracts.language import FileFacts, LanguageAdapter

__all__ = [
    "CHANGE_DAYS",
    "DOCUMENTS_DIR",
    "HISTORY_FILE",
    "MODULE_FOLDERS",
    "WHOLE_STORE",
    "JobInputs",
    "Profile",
    "TrialChange",
    "UnknownPartError",
    "append_history",
    "attach_jobs",
    "big_functions",
    "change_coupling",
    "check_command",
    "complex_functions",
    "costly_edges",
    "costly_edges_section",
    "documents_folder",
    "history_file",
    "history_record",
    "hotspots",
    "keep_document",
    "kept_costly_edges",
    "kept_document",
    "latest_document",
    "layers_of",
    "load_profile",
    "mark_painful",
    "measure",
    "module_folders",
    "module_folders_line",
    "module_jobs",
    "module_of",
    "module_trend",
    "project_documents_folder",
    "project_history_file",
    "read_history",
    "recent_deliveries",
    "recent_delivery_effect",
    "self_review_line",
    "source_root",
    "sublevels",
    "tab_sublevels",
    "tried_change",
    "tried_lines",
    "upward_imports_created",
    "whole_store",
]

#: The history file's name in the state folder: one JSON line per main commit.
HISTORY_FILE = _measure.HISTORY_FILE
#: The folder in the state folder that keeps one whole document per commit.
DOCUMENTS_DIR = _measure.DOCUMENTS_DIR
#: The system field that names what takes the store's whole contract.
WHOLE_STORE = _history.WHOLE_STORE


# Measuring.


def measure(
    root: Path,
    coverage: dict[str, Any] | None = None,
    *,
    adapter: LanguageAdapter,
    profile: Profile = CLEAN,
    changes: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Measure the tree at ``root``; ``coverage`` is coverage.py's map, ``changes`` commits per module."""
    return _measure.measure(root, coverage, adapter=adapter, profile=profile, changes=changes)


def costly_edges(
    root: Path, count: int, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> list[_edges.Edge]:
    """The ``count`` import edges whose removal alone lowers propagation cost most (issue #4205)."""
    return _edges.measure_ranked(root, count, adapter=adapter, profile=profile)


#: A trial named a module or import the graph does not hold (issue #4267).
UnknownPartError = _trial.UnknownPartError

#: A change to try on the import graph: a cut or join, and the imports a cut adds (issue #5384).
TrialChange = _trial.Change


def tried_change(
    root: Path, change: TrialChange, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> dict[str, Any]:
    """Read the tree at ``root`` and try ``change``, with the imports it adds; no file changes."""
    read = _edges.by_module((adapter.read(root, p) for p in adapter.files(root)), profile)
    return _trial.tried(read, change, profile)


def tried_lines(result: Mapping[str, Any]) -> list[str]:
    """A trial's result as the lines ``dev-org quality --try-cut`` and ``--try-join`` print."""
    return _trial.lines(result)


def costly_edges_section(facts: Iterable[FileFacts], profile: Profile = CLEAN) -> dict[str, Any]:
    """The document's section of the costliest import edges and each module's own file."""
    return _edges.section(facts, profile)


def kept_costly_edges(doc: Mapping[str, Any]) -> tuple[list[_edges.Edge], dict[str, str]]:
    """The costliest import edges and module files a kept document holds; none when it predates them."""
    return _edges.kept(doc)


#: The document's field of how much each module's folder holds of its own (issue #5856).
MODULE_FOLDERS = _module_folders.FIELD


def module_folders(checkout: Path) -> dict[str, Any]:
    """How much each module's folder in ``checkout`` holds of its own, with totals and the tests' share."""
    return _module_folders.measure(checkout)


def module_folders_line(part: Mapping[str, Any] | None) -> str:
    """The one line of the module folders' totals, as ``dev-org quality`` prints it."""
    return _module_folders.totals_line(dict(part) if part else None)


def module_of(rel: Path, profile: Profile = CLEAN) -> str:
    """The module a file belongs to under ``profile``."""
    return _measure.module_of(rel, profile)


def keep_document(folder: Path, doc: dict[str, Any]) -> bool:
    """Keep the whole document of ``doc['commit']`` once; True when it was written."""
    return _measure.keep_document(folder, doc)


def kept_document(folder: Path, commit: str | None = None) -> dict[str, Any] | None:
    """The kept document of ``commit``, or the newest kept one; None when there is none."""
    return _measure.kept_document(folder, commit)


def latest_document(checkout: Path, folder: Path | None = None) -> dict[str, Any] | None:
    """The kept document of the checkout's commit, else the newest kept one, else None."""
    return _measure.latest(checkout, folder)


def history_file() -> Path:
    """Where dev-org's own quality history is kept."""
    return _measure.history_file()


def documents_folder() -> Path:
    """Where dev-org's own whole document of each measured commit is kept."""
    return _measure.documents_folder()


def self_review_line(trace: Path, now: datetime) -> str:
    """How the deliveries' self-reviews in ``trace`` ended over the last 14 days (issue #4282)."""
    return _self_reviews.outcome_line(_self_reviews.read_rounds(trace), now)


# Another project's store.


def project_history_file(checkout: Path) -> Path:
    """The quality history of the project at ``checkout``."""
    return _project_store.history_file(checkout)


def project_documents_folder(checkout: Path) -> Path:
    """The folder of the whole documents of the project at ``checkout``."""
    return _project_store.documents_folder(checkout)


# History.


def append_history(path: Path, rec: dict[str, Any], now: datetime | None = None) -> bool:
    """Append ``rec`` unless its commit is kept already; True when written."""
    return _history.append(path, rec, now)


def read_history(path: Path) -> list[dict[str, Any]]:
    """Every kept history record, oldest first."""
    return _history.read(path)


def history_record(doc: dict[str, Any], earlier: list[dict[str, Any]]) -> dict[str, Any]:
    """The history line of ``doc``."""
    return _history.record(doc, earlier)


def module_trend(records: Iterable[dict[str, Any]], module: str) -> list[str]:
    """One line per kept record for ``module``."""
    return _history.module_trend(records, module)


def big_functions(facts: Iterable[FileFacts], profile: Profile) -> list[dict[str, Any]]:
    """Every function over the profile's complexity or length limit, with its module."""
    return _history.big_functions(facts, profile)


def change_coupling(commits: Iterable[set[str]], profile: Profile) -> list[dict[str, Any]]:
    """Pairs of modules that often changed in the same commits, strongest first."""
    return _history.change_coupling(commits, profile)


def whole_store(facts: Iterable[FileFacts]) -> list[str] | None:
    """What takes the store's whole contract from outside it."""
    return _history.whole_store(facts)


# Grooming.


def hotspots(
    doc: Mapping[str, Any], changes: Mapping[str, int], deliveries: Mapping[str, Mapping[str, int]]
) -> list[dict[str, Any]]:
    """The modules ranked as the Quality tab's Hotspots ranks them."""
    return _groom.hotspots(doc, changes, deliveries)


def source_root(doc: Mapping[str, Any]) -> str:
    """The repository folder the document's ``path:function`` entries are relative to."""
    return _groom.source_root(doc)


def check_command(doc: Mapping[str, Any]) -> str:
    """The test command a cleanup names for the document's language."""
    return _groom.check_command(doc)


def complex_functions(row: Mapping[str, Any], root: str) -> tuple[tuple[str, str, int], ...]:
    """Each function of ``row`` over complexity 10, as path, name and complexity."""
    return _groom.complex_functions(row, root)


# Profile, stability and sub-levels.


def load_profile(checkout: Path) -> Profile:
    """The quality profile of the project at ``checkout``."""
    return _profile.load(checkout)


def mark_painful(doc: dict[str, Any]) -> None:
    """Mark each module in the zone of pain that changes often."""
    _stability.mark_painful(doc)


def layers_of(root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN) -> list[str]:
    """The layers that hold a module of the tree at ``root``, by name."""
    return _sublevels.layers_of(root, adapter=adapter, profile=profile)


def sublevels(
    root: Path, layer: str, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> dict[str, Any]:
    """The sub-levels of ``layer`` from the bottom up, and its imports that point up."""
    return _sublevels.show(root, layer, adapter=adapter, profile=profile)


def tab_sublevels(root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN) -> list[dict[str, Any]]:
    """The sub-levels of core, commands and service, as the Quality tab shows them (issue #3097)."""
    return _sublevels.for_the_tab(root, adapter=adapter, profile=profile)


# Deliveries and jobs.


def recent_deliveries() -> dict[str, dict[str, int]]:
    """Per module, what the recent deliveries went through, from dev-org's own trace."""
    return _deliveries.recent()


def recent_delivery_effect() -> dict[str, Any]:
    """The system's delivery effect from dev-org's own trace."""
    return _effect.recent()


def module_jobs(inputs: JobInputs, profile: Profile = CLEAN) -> dict[str, dict[str, Any]]:
    """Each module's job measures."""
    return _jobs.module_jobs(inputs, profile)


def attach_jobs(
    doc: dict[str, Any], jobs: dict[str, dict[str, Any]], profile: Profile = CLEAN
) -> dict[str, Any]:
    """``doc``'s module rows with their job measures added."""
    return _jobs.attach(doc, jobs, profile)


# Moving a symbol.


def upward_imports_created(
    before: list[FileFacts], after: list[FileFacts], known: set[str], profile: Profile
) -> list[str]:
    """Each upward import of ``after`` that ``before`` did not hold."""
    return _moved_upward.created(before, after, known, profile)
