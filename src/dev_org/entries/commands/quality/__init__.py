"""``dev-org quality``: the checkout's code quality per module, layer and system (issue #1609).

Measures ``src/dev_org`` of the current checkout with :mod:`dev_org.core.observe.quality.quality`,
and reads line and branch coverage from ``coverage.json`` when the checkout has
one. A Rust project (a ``Cargo.toml``, no ``pyproject.toml`` and no
``src/dev_org``) is measured with the Rust adapter, its coverage read from
``cargo llvm-cov``'s JSON report (issue #3195). ``quality_reading.adapter_for`` is
the one place that choice is made (issue #3225); this command knows only the
adapter contract (issue #3377). ``--json`` prints the whole ``dev-org.quality.v1`` document, and
``--hotspots`` the Hotspots ranking the Quality tab shows (issue #2214). ``--sublevels``
prints the inner order of one layer (issue #3006). ``--record``
appends the system's record for the checked-out commit to the history file in
the state folder, once per commit; ``--history`` prints that file.
"""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.generation.build.runner import _git as runner_git
from dev_org.core.observe.quality import quality_door as quality
from dev_org.entries.cli import cli_shell
from dev_org.foundation.state import forms
from dev_org.service.journal import quality_backfill, quality_reading

if TYPE_CHECKING:
    import argparse

    from dev_org.model.contracts.adapter_contracts.language import LanguageAdapter

#: The history file's name in the state folder: one JSON line per main commit.
HISTORY_FILE = quality.HISTORY_FILE
#: The folder in the state folder that keeps one whole document per commit (issue #1791).
DOCUMENTS_DIR = quality.DOCUMENTS_DIR
#: The coverage.py JSON report read when the checkout has one.
COVERAGE_FILE = "coverage.json"
#: The schema of the document ``--hotspots --json`` prints (issue #2214).
HOTSPOTS_SCHEMA = "dev-org.quality-hotspots.v1"


def history_path() -> Path:
    """Where the quality history is kept."""
    return quality.history_file()


def documents_path() -> Path:
    """Where the whole document of each recorded commit is kept."""
    return quality.documents_folder()


def _history_of(checkout: Path) -> Path:
    """The history file of ``checkout``: a Rust project's own, else dev-org's (issue #3213)."""
    return quality.project_history_file(checkout) if quality_reading.is_rust(checkout) else history_path()


def documents_of(checkout: Path) -> Path:
    """The folder of ``checkout``'s kept documents: a Rust project's own, else dev-org's."""
    return (
        quality.project_documents_folder(checkout) if quality_reading.is_rust(checkout) else documents_path()
    )


def _git_dir(checkout: Path) -> Path:
    dot = checkout / ".git"
    if dot.is_file():
        return (checkout / dot.read_text(encoding="utf-8").removeprefix("gitdir:").strip()).resolve()
    return dot


def _ref(git_dir: Path, ref: str) -> str:
    common = git_dir / "commondir"
    places = [git_dir]
    if common.exists():
        places.append((git_dir / common.read_text(encoding="utf-8").strip()).resolve())
    for place in places:
        loose = place / ref
        if loose.is_file():
            return loose.read_text(encoding="utf-8").strip()
        packed = place / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0]
    return ""


def commit_of(checkout: Path) -> str:
    """The commit the checkout stands on, read from its git folder; empty outside git."""
    git_dir = _git_dir(checkout)
    head = git_dir / "HEAD"
    if not head.is_file():
        return ""
    text = head.read_text(encoding="utf-8").strip()
    return _ref(git_dir, text.removeprefix("ref:").strip()) if text.startswith("ref:") else text


def _coverage(checkout: Path) -> dict[str, Any] | None:
    path = checkout / COVERAGE_FILE
    if not path.exists():
        return None
    return dict(json.loads(path.read_text(encoding="utf-8")).get("files", {}))


def changes_from(checkout: Path) -> dict[str, str]:
    """The ref and commit the change history is read from: ``origin/main`` when it exists, else HEAD.

    A local ``main`` is never used: a shared repository's local main can stand
    thousands of commits behind, and would count only its old changes (issue #4143).
    """
    remote = _ref(_git_dir(checkout), "refs/remotes/origin/main")
    if remote:
        return {"ref": "origin/main", "commit": remote}
    return {"ref": "HEAD", "commit": commit_of(checkout)}


def main_commits(checkout: Path) -> list[set[str]]:
    """The files under src/dev_org each first-parent commit on origin/main (else HEAD) changed in 30 days."""
    ref = changes_from(checkout)["ref"]
    since = f"--since={quality.CHANGE_DAYS}.days"
    try:
        out = runner_git(checkout, "log", "--first-parent", since, "--name-only", "--format=format:@@", ref)
    except OSError, subprocess.CalledProcessError:
        return []
    blocks = (b.splitlines() for b in out.split("@@"))
    return [c for c in (_sources(b) for b in blocks) if c]


def _sources(names: list[str]) -> set[str]:
    prefix = "src/dev_org/"
    return {f.removeprefix(prefix) for f in names if f.startswith(prefix) and f.endswith(".py")}


def module_changes(commits: list[set[str]], profile: quality.Profile) -> dict[str, int]:
    """Per module, the commits on main in the last 30 days that changed one of its files."""
    counts: Counter[str] = Counter()
    for files in commits:
        counts.update({quality.module_of(Path(f), profile) for f in files})
    return dict(counts)


def _attach_changes(doc: dict[str, Any], changes: dict[str, int]) -> None:
    for row in doc.get("modules", []):
        row["changes"] = changes.get(str(row["module"]), 0)


def _job_inputs(
    checkout: Path, root: Path, profile: quality.Profile, adapter: LanguageAdapter
) -> quality.JobInputs:
    paths = adapter.files(root)
    facts = [adapter.read(root, p) for p in paths]
    modules = {quality.module_of(p.relative_to(root), profile) for p in paths}
    return quality.JobInputs(
        facts=facts,
        units=quality_reading.job_units(root, paths),
        commits=main_commits(checkout),
        sentences={m: quality_reading.job_sentence(root, m) for m in modules},
    )


def _source_root(checkout: Path) -> Path:
    """The measured Python source of ``checkout``; a usage error naming the languages when there is none."""
    root = checkout / "src" / "dev_org"
    if not root.is_dir():
        raise cli_shell.usage(
            f"found no Python or Rust source to measure under {checkout}",
            why="dev-org quality measures Python (a src/dev_org folder) and Rust"
            " (a Cargo.toml and no pyproject.toml)",
            next_step="run it from the root of a Python or Rust checkout",
        )
    return root


def _measured_root(checkout: Path, adapter: LanguageAdapter) -> Path:
    """The folder ``adapter`` measures: the crate's source for Rust, ``src/dev_org`` otherwise."""
    if quality_reading.is_rust_adapter(adapter):
        return quality_reading.rust_source(checkout)
    return _source_root(checkout)


def rust_document(checkout: Path, adapter: LanguageAdapter) -> dict[str, Any]:
    """The quality document of a Rust project, its coverage from the ``cargo llvm-cov`` report."""
    profile = quality.load_profile(checkout)
    cov = quality_reading.rust_coverage(checkout)
    doc = quality.measure(_measured_root(checkout, adapter), cov, adapter=adapter, profile=profile)
    quality.mark_painful(doc)
    return doc


def _stamped(checkout: Path, doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "commit": commit_of(checkout),
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        **doc,
    }


def document(checkout: Path) -> dict[str, Any]:
    """The quality document of ``checkout``, with its commit and the time it was measured."""
    adapter = quality_reading.adapter_for(checkout)
    if quality_reading.is_rust_adapter(adapter):
        return _stamped(checkout, rust_document(checkout, adapter))
    root = _measured_root(checkout, adapter)
    profile = quality.load_profile(checkout)
    inputs = _job_inputs(checkout, root, profile, adapter)
    changes = module_changes(inputs.commits, profile)
    doc = quality.measure(root, _coverage(checkout), adapter=adapter, profile=profile, changes=changes)
    quality.attach_jobs(doc, quality.module_jobs(inputs, profile), profile)
    doc["big_functions"] = quality.big_functions(inputs.facts, profile)
    doc["costly_edges"] = quality.costly_edges_section(inputs.facts, profile)
    doc["system"][quality.WHOLE_STORE] = quality.whole_store(inputs.facts)
    _attach_changes(doc, changes)
    doc["changes_from"] = changes_from(checkout)
    doc["change_coupling"] = quality.change_coupling(inputs.commits, profile)
    doc["sublevels"] = quality.tab_sublevels(root, adapter=adapter, profile=profile)
    doc[quality.MODULE_FOLDERS] = quality.module_folders(checkout)
    quality.mark_painful(doc)
    return _stamped(checkout, doc)


def history_record(doc: dict[str, Any], earlier: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The line the history keeps for one measurement: layers, system, changed modules, big functions."""
    return quality.history_record(doc, earlier or [])


def _print_history(module: str | None) -> None:
    records = quality.read_history(_history_of(Path.cwd()))
    if not module:
        cli_shell.result(json.dumps(records, indent=2))
        return
    for line in quality.module_trend(records, module):
        cli_shell.result(line)


def _line(name: str, row: dict[str, Any]) -> str:
    cov = "-" if row["coverage"] is None else f"{row['coverage']}%"
    over = "-" if row["over_10"] is None else row["over_10"]
    return f"{row['grade'] or '-'}  {name:<28} lines {row['lines']:>6}  cc>10 {over:>3}  cov {cov}"


def quality_command(args: argparse.Namespace) -> int:
    """Code quality of this checkout: each module, each layer and the system, graded A to E.

    ``--json`` prints the whole document; ``--hotspots`` prints the Hotspots
    ranking, worst first; ``--sublevels LAYER`` prints the inner order of one
    layer, from the bottom up; ``--record`` appends this commit's record to the
    history once; ``--history`` prints the history.
    """
    if getattr(args, "history", False):
        _print_history(getattr(args, "module", None))
        return 0
    if getattr(args, "backfill", False):
        return _backfill(getattr(args, "days", None))
    if _printed_a_ranking(args):
        return 0
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(as_the_tab_sees_it(Path.cwd()), indent=2))
        return 0
    doc = document(Path.cwd())
    if getattr(args, "record", False):
        _record(doc)
    else:
        print_lines(doc)
        cli_shell.result(self_review_line())
    return 0


def _printed_a_ranking(args: argparse.Namespace) -> bool:
    """Print the hotspots, one layer's sub-levels or the costliest edges when asked; True when printed."""
    if getattr(args, "hotspots", False):
        _print_hotspots(args)
    elif getattr(args, "sublevels", None):
        _print_sublevels(args)
    elif getattr(args, "edges", None):
        _print_edges(args.edges)
    elif getattr(args, "try_cut", None) or getattr(args, "try_join", None):
        _print_trial(args)
    else:
        return False
    return True


def self_review_line(now: datetime | None = None) -> str:
    """How the deliveries' self-reviews ended over the last 14 days, from the rig's trace (issue #4282)."""
    return quality.self_review_line(forms.config_dir() / "follow.jsonl", now or datetime.now(UTC))


def _record(doc: dict[str, Any]) -> None:
    """Keep this measurement in the history and its whole document beside it, each once per commit."""
    history, documents = _history_of(Path.cwd()), documents_of(Path.cwd())
    written = record_in_history(Path.cwd(), doc)
    state = "recorded" if written else "already recorded"
    cli_shell.result(f"{state}: {doc['commit'][:8]} in {history}")
    kept = quality.keep_document(documents, doc)
    state = "kept" if kept else "already kept"
    cli_shell.result(f"{state}: {doc['commit'][:8]} document in {documents}")


def record_in_history(checkout: Path, doc: dict[str, Any]) -> bool:
    """Append ``doc``'s record to ``checkout``'s history unless its commit is there; True when written."""
    history = _history_of(checkout)
    return quality.append_history(history, history_record(doc, quality.read_history(history)))


def _backfill(days: str | None) -> int:
    """Rebuild the history for the last ``days`` days of main, one measurement at a time."""
    if not (days or "").isdigit() or int(days or 0) < 1:
        raise cli_shell.usage(
            f"--days must be a whole number of days, not {days!r}",
            why="--backfill measures the last commit of each of the last N days on main",
            next_step="run dev-org quality --backfill --days 14",
        )
    history = _history_of(Path.cwd())
    added = quality_backfill.backfill(Path.cwd(), int(days or 0), history, document)
    for sha in added:
        cli_shell.result(f"rebuilt: {sha[:8]} in {history}")
    cli_shell.result(f"rebuilt {len(added)} day(s); the other days were in the history already")
    return 0


def kept_or_measured(checkout: Path) -> dict[str, Any]:
    """The kept document of the checkout's commit; measured and kept once when there is none."""
    commit = commit_of(checkout)
    kept = quality.kept_document(documents_of(checkout), commit) if commit else None
    if kept is not None:
        return kept
    doc = document(checkout)
    if doc["commit"]:
        quality.keep_document(documents_of(checkout), doc)
    return doc


def as_the_tab_sees_it(checkout: Path) -> dict[str, Any]:
    """The kept or measured document with each module's changes and the recent delivery counts.

    A document kept before the changes were measured gets them from main now,
    and one kept before painful modules were marked gets the marks;
    the delivery counts come from dev-org's trace, as the Quality tab reads them.
    """
    doc = kept_or_measured(checkout)
    if any("changes" not in row for row in doc.get("modules", [])):
        _attach_changes(doc, module_changes(main_commits(checkout), quality.load_profile(checkout)))
        doc["changes_from"] = changes_from(checkout)
    if "change_coupling" not in doc:
        profile = quality.load_profile(checkout)
        doc["change_coupling"] = quality.change_coupling(main_commits(checkout), profile)
    if quality.MODULE_FOLDERS not in doc and (checkout / "src" / "dev_org").is_dir():
        doc[quality.MODULE_FOLDERS] = quality.module_folders(checkout)
    quality.mark_painful(doc)
    doc["deliveries"] = quality.recent_deliveries()
    doc["delivery_effect"] = quality.recent_delivery_effect()
    return doc


#: The findings each hotspot row lists, by the module row's key and a short label.
FINDINGS = (
    ("over_10", "cc>10"),
    ("noqa", "noqa"),
    ("functions_over_80", "fn>80"),
    ("files_over_800", "file>800"),
    ("upward_imports", "up"),
    ("extra_jobs", "jobs"),
)


def _found(row: dict[str, Any]) -> dict[str, int]:
    jobs = row.get("jobs") or {}
    found = {key: int(row.get(key) or 0) for key, _ in FINDINGS[:-1]}
    found["extra_jobs"] = int(jobs.get("extra_jobs") or 0)
    return found


def hotspot_rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The Hotspots ranking, worst first, with each module's grades and findings beside it."""
    rows = {str(m["module"]): m for m in doc.get("modules", [])}
    changes = {name: int(row.get("changes") or 0) for name, row in rows.items()}
    ranked = quality.hotspots(doc, changes, doc.get("deliveries") or {})
    return [
        {
            **h,
            "grade": rows[h["module"]].get("grade"),
            "grades": rows[h["module"]].get("grades") or {},
            "found": _found(rows[h["module"]]),
        }
        for h in ranked
    ]


def hotspot_line(i: int, row: dict[str, Any]) -> str:
    """One hotspot as a line: rank, module, score, changes, grades and findings."""
    grades = " ".join(f"{k} {v or '-'}" for k, v in row["grades"].items())
    found = " ".join(f"{label} {row['found'][key]}" for key, label in FINDINGS)
    head = f"{i:>3}  {row['module']:<28} score {row['score']:>5}  chg {row['changes']:>3}"
    return f"{head}  find {row['findings']:>3}  [{found}]  {grades}"


def _print_hotspots(args: argparse.Namespace) -> None:
    doc = as_the_tab_sees_it(Path.cwd())
    rows = hotspot_rows(doc)
    if getattr(args, "json", False):
        out = {"schema": HOTSPOTS_SCHEMA, "commit": doc.get("commit", ""), "hotspots": rows}
        cli_shell.result(json.dumps(out, indent=2))
        return
    for i, row in enumerate(rows, 1):
        cli_shell.result(hotspot_line(i, row))


def sublevel_lines(found: dict[str, Any]) -> list[str]:
    """One layer's sub-levels from the bottom up, then each import that points up the map's order."""
    levels, up, unplaced = found["sublevels"], found["upward"], found["unplaced"]
    count = sum(len(modules) for modules in levels)
    lines = [f"layer {found['layer']}: {count} modules in {len(levels)} sub-levels, from the bottom up"]
    lines += [f"sub-level {i} ({len(names)}): {', '.join(names)}" for i, names in enumerate(levels)]
    lines.append(f"imports that point up the module map's order: {len(up)}")
    lines += [f"  {e['file']}:{e['line']} imports {e['to']}" for e in up]
    lines.append(
        f"not checked, the module map's order does not name them: {len(unplaced)} of {count} modules"
    )
    return lines


def _print_sublevels(args: argparse.Namespace) -> None:
    checkout = Path.cwd()
    adapter = quality_reading.adapter_for(checkout)
    root, profile = _measured_root(checkout, adapter), quality.load_profile(checkout)
    layers = quality.layers_of(root, adapter=adapter, profile=profile)
    if args.sublevels not in layers:
        raise cli_shell.usage(
            f"found no layer named {args.sublevels!r}",
            why=f"the layers of this checkout are {', '.join(layers)}",
            next_step="run dev-org quality --sublevels core",
        )
    found = quality.sublevels(root, args.sublevels, adapter=adapter, profile=profile)
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(found, indent=2))
        return
    for line in sublevel_lines(found):
        cli_shell.result(line)


def _print_edges(count: str) -> None:
    """Print the ``count`` import edges whose removal alone lowers propagation cost most (issue #4205)."""
    if not str(count).isdigit() or int(count) < 1:
        raise cli_shell.usage(
            f"--edges must be a whole number of edges, not {count!r}",
            why="--edges lists that many import edges, the costliest first",
            next_step="run dev-org quality --edges 10",
        )
    checkout = Path.cwd()
    adapter = quality_reading.adapter_for(checkout)
    root, profile = _measured_root(checkout, adapter), quality.load_profile(checkout)
    cli_shell.result("gain  importer -> imported  names that cross")
    for edge in quality.costly_edges(root, int(count), adapter=adapter, profile=profile):
        cli_shell.result(edge.line())


def _print_trial(args: argparse.Namespace) -> None:
    """Print what cutting or joining two modules would do, tried on the graph alone (issue #4267)."""
    change, spec = ("cut", args.try_cut) if getattr(args, "try_cut", None) else ("join", args.try_join)
    checkout = Path.cwd()
    adapter = quality_reading.adapter_for(checkout)
    root, profile = _measured_root(checkout, adapter), quality.load_profile(checkout)
    try:
        asked = quality.TrialChange(change, spec, getattr(args, "add", None) or ())
        result = quality.tried_change(root, asked, adapter=adapter, profile=profile)
    except quality.UnknownPartError as error:
        raise cli_shell.usage(
            f"--try-{change} {spec}: {error.what}",
            why=f"--try-{change} and each --add need two modules of the import graph, written A:B",
            next_step="run dev-org quality --edges 10 to see module names and imports",
        ) from error
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(result, indent=2))
        return
    for line in quality.tried_lines(result):
        cli_shell.result(line)


def print_lines(doc: dict[str, Any]) -> None:
    """Print the report: the system, each layer and module, and where the changes were counted from."""
    cli_shell.result(_line("system", doc["system"]))
    for row in doc["layers"]:
        cli_shell.result(_line(f"layer {row['layer']}", row))
    for row in doc["modules"]:
        cli_shell.result(_line(row["module"], row))
    if doc.get(quality.MODULE_FOLDERS):
        cli_shell.result(quality.module_folders_line(doc[quality.MODULE_FOLDERS]))
    if doc.get("changes_from"):
        cli_shell.result(changes_from_line(doc["changes_from"]))


def changes_from_line(source: dict[str, str]) -> str:
    """The report's line naming the ref and commit the changes were counted from."""
    commit = source.get("commit", "")[:8] or "no commit"
    return f"changes counted from {source.get('ref', 'HEAD')} at {commit}"
