"""Measure dev-org's code quality for the Quality tab demo.

Reads src/dev_org (tests left out), and writes one JSON file the demo draws:
complexity per function (radon), size, the import graph between modules and
layers, suppressed complexity rules, and line/branch coverage when a
coverage.py JSON report is given.

Run from the repository root:

    uv run --with radon python docs/design/tui-demo/quality_measure.py OUT.json [--cov cov.json] [--history N]

``--history N`` also measures the last N days of the checked-out main (one commit per day,
the last one of the day): complexity, size and suppressed rules, read from
the commits themselves. Coverage is never back-filled.

This prototype is kept as written and is not held to the repository's lint.
"""

from __future__ import annotations

import ast
import json
import re
import statistics
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

SRC = Path("src/dev_org")
BIG_FILE = 800
LONG_FUNC = 80
COMPLEXITY_CODES = {"C901", "PLR0911", "PLR0912", "PLR0913", "PLR0915", "PLR0917"}
_NOQA_RE = re.compile(r"# noqa:?\s*([^#\n]*)")

#: Layer of each top-level package or file, and its rank: an import may point
#: to the same or a lower rank, never a higher one. The order follows
#: tests/test_architecture.py (state <- policy/agents/gateway <- core) and the
#: module map (service above core; commands, views and APIs on top).
LAYER_OF_TOP = {
    "state": "state", "policy": "policy", "schemas": "support", "knowledge": "support",
    "_version": "support", "identity": "support", "gh_auth": "support", "issued_tokens": "support",
    "profile": "support", "hub_facts": "support", "hub_init": "support", "hub_log": "support",
    "hub_repo": "support", "__init__": "support",
    "agents": "agents", "gateway": "gateway", "providers": "machines", "runtime": "machines",
    "core": "core",
    "service": "service", "settings": "service", "follow": "service", "loop_control": "service",
    "reconcilers": "service",
    "commands": "commands", "cli": "commands", "cli_shell": "commands", "cli_view": "commands",
    "completion": "commands",
    "tui": "tui", "voice": "voice", "rest": "api", "mcp": "api",
}
#: The shared core files the module map calls core-common: gateway and the
#: adapters may use them (docs/design/module-map.md, "Proposed modules").
CORE_COMMON = {"core.labels", "core.branches", "core.board", "core.board_states", "core.lifecycle",
               "core.slice_parser", "core.verdicts", "core.record"}
RANK = {"state": 0, "support": 0, "policy": 1, "core-common": 1, "agents": 2, "gateway": 2, "machines": 2, "core": 3,
        "service": 4, "commands": 5, "tui": 5, "voice": 5, "api": 5}
#: Rules tests/test_architecture.py enforces (rule 2 and rule 5).
FORBIDDEN = {
    "core": ("dev_org.adapters.machines.providers", "dev_org.adapters.machines.runtime", "dev_org.adapters.agents.acp_adapter",
             "dev_org.adapters.gateway.github", "dev_org.adapters.gateway.redmine"),
    "providers": ("dev_org.adapters.agents", "dev_org.adapters.gateway"),
}


#: Packages that are grab-bags of many files rather than one module: each file
#: or sub-folder in them counts as its own module.
SPLIT = ("core", "commands")


def module_of(rel: Path) -> str:
    """The module a source file belongs to: a top-level package or file; inside core, its file or folder."""
    parts = rel.with_suffix("").parts
    if parts[0] in SPLIT and len(parts) > 1:
        return f"{parts[0]}.{parts[1]}"
    return parts[0]


def layer_of(module: str) -> str:
    if module in CORE_COMMON:
        return "core-common"
    return LAYER_OF_TOP.get(module.split(".")[0], "support")


def source_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "tests" not in p.relative_to(root).parts
                  and "__pycache__" not in p.parts)


def noqa_count(text: str) -> int:
    n = 0
    for line in text.splitlines():
        m = _NOQA_RE.search(line)
        if m:
            seg = m.group(1).split("-", 1)[0]
            n += sum(1 for t in re.split(r"[, ]+", seg) if t.strip() in COMPLEXITY_CODES)
    return n


def radon(root: Path) -> dict:
    out = subprocess.run(["radon", "cc", "-j", str(root), "--exclude", "*/tests/*"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def functions(blocks: list[dict]):
    for b in blocks:
        if b["type"] in ("function", "method"):
            yield b
            stack = list(b.get("closures", []))
            while stack:
                c = stack.pop()
                yield c
                stack += c.get("closures", [])


def _type_checking(node: ast.If) -> bool:
    t = node.test
    return (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (
        isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING")


def imports(path: Path, rel: Path) -> list[tuple[str, bool]]:
    """(target dotted name, at module top level) for each dev_org import, type-only ones left out."""
    tree = ast.parse(path.read_text())
    pkg = ["dev_org", *rel.with_suffix("").parts]
    pkg = pkg[:-1]  # the package a relative import starts from
    found: list[tuple[str, bool]] = []

    def walk(node, top: bool):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If) and _type_checking(child):
                continue
            if isinstance(child, ast.Import):
                found.extend((a.name, top) for a in child.names if a.name.startswith("dev_org."))
            elif isinstance(child, ast.ImportFrom):
                if child.level:
                    base = pkg[: len(pkg) - (child.level - 1)] if child.level > 1 else pkg
                    mod = ".".join(base + ([child.module] if child.module else []))
                else:
                    mod = child.module or ""
                if mod == "dev_org" or mod.startswith("dev_org."):
                    for a in child.names:
                        found.append((f"{mod}.{a.name}", top))
            inner = top and not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            walk(child, inner)

    walk(tree, True)
    return found


def target_module(name: str, known: set[str]) -> str | None:
    parts = name.removeprefix("dev_org.").split(".")
    if not parts or not parts[0]:
        return None
    if parts[0] in SPLIT and len(parts) > 1 and f"{parts[0]}.{parts[1]}" in known:
        return f"{parts[0]}.{parts[1]}"
    if parts[0] in SPLIT:
        return f"{parts[0]}.__init__" if f"{parts[0]}.__init__" in known else None
    return parts[0] if parts[0] in known else None


def sccs(graph: dict[str, set[str]]) -> list[list[str]]:
    index, low, on, stack, out, i = {}, {}, set(), [], [], [0]
    sys.setrecursionlimit(10000)

    def visit(v):
        index[v] = low[v] = i[0]; i[0] += 1; stack.append(v); on.add(v)
        for w in graph.get(v, ()):
            if w not in index:
                visit(w); low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop(); on.discard(w); comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    for v in list(graph):
        if v not in index:
            visit(v)
    return out


def responsibility(paths: list[Path]) -> dict[str, dict]:
    """How many jobs each module seems to do, and whether it says which one (MOD-R1).

    A module should have one responsibility, stated in one sentence in the
    ``AGENTS.md`` of its folder. The sentence is looked for as a line starting
    "Responsibility". The measure of the job count is the module's files grouped by
    the imports between them, lazy ones too: files that never reach each other,
    directly or through a third file of the module, form separate parts, and a
    module of two or more parts most likely does two or more jobs. The package's
    own ``__init__.py`` is left out, since it gathers the parts without joining them.
    A module that is a single file has no folder: its opening docstring states its job.
    """
    by_mod: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for path in paths:
        rel = path.relative_to(SRC)
        dotted = "dev_org." + ".".join(rel.with_suffix("").parts).removesuffix(".__init__")
        by_mod[module_of(rel)].append((dotted, path))
    out: dict[str, dict] = {}
    for mod, members in by_mod.items():
        top = "dev_org." + mod
        names = [n for n, _ in members if n != top] or [n for n, _ in members]
        parent = {n: n for n in names}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for name, path in members:
            if name not in parent:
                continue
            rel = path.relative_to(SRC)
            for target, _top in imports(path, rel):
                hit = max((n for n in names if target == n or target.startswith(n + ".")), key=len, default=None)
                if hit and hit != name:
                    parent[find(hit)] = find(name)
        groups: dict[str, list[str]] = defaultdict(list)
        for n in names:
            groups[find(n)].append(n.removeprefix(top + ".").removeprefix("dev_org."))
        folder = SRC / Path(*mod.split("."))
        agents = folder / "AGENTS.md"
        if folder.is_dir():
            stated = agents.is_file() and any(
                line.lstrip("#*- ").lower().startswith("responsibility") for line in agents.read_text().splitlines())
        else:
            # A module that is one file states its job in the file's opening docstring.
            stated = bool(ast.get_docstring(ast.parse(folder.with_suffix(".py").read_text())))
        out[mod] = {"parts": len(groups), "stated": stated,
                    "part_files": sorted((sorted(g) for g in groups.values()), key=len, reverse=True)}
    return out


#: Words that, in a module's one job sentence, say it has more than one job, or none in
#: particular (Clean Code's test: describe it in about 25 words without "and"; a vague
#: verb such as "manage" names no job at all). "or" and "if" are left out: in a
#: docstring they mostly qualify the one job ("a PR or an issue"), not add a second.
MIXED_WORDS = re.compile(r"\b(and|also|as well as|manage[sd]?|handles?|various|misc|utilities|helpers?)\b", re.I)


def job_sentence(mod: str) -> str:
    """The sentence a module writes its job in: AGENTS.md 'Responsibility' line, or the docstring's first line."""
    folder = SRC / Path(*mod.split("."))
    if folder.is_dir():
        agents = folder / "AGENTS.md"
        if not agents.is_file():
            return ""
        for line in agents.read_text().splitlines():
            text = line.lstrip("#*- ")
            if text.lower().startswith("responsibility"):
                return text.split(":", 1)[-1].strip()
        return ""
    file = folder.with_suffix(".py")
    if not file.is_file():  # a generated file, such as _version.py, that is not in the checkout
        return ""
    doc = ast.get_docstring(ast.parse(file.read_text())) or ""
    return doc.strip().splitlines()[0] if doc.strip() else ""


def mixed_words(sentence: str) -> list[str]:
    """The words in a job sentence that point to more than one job, each once, lower case."""
    return sorted({m.group(0).lower() for m in MIXED_WORDS.finditer(sentence)})


def change_reasons(paths: list[Path], days: int = 30, bulk: int = 25, together: int = 2) -> dict[str, dict]:
    """How many separate reasons to change each module showed on main in the last ``days`` days.

    Clean Architecture's form of the rule: a module answers to one reason to change.
    Each commit on main is one delivered issue (pull requests are squashed), so the
    files of a module that changed in the same commits change for the same reason.
    Two files are joined when they changed together in at least ``together``
    commits; commits that touched more than ``bulk`` source files (renames, sweeps)
    say nothing about reasons and are left out. Files that did not change at all
    are left out too. The groups left are the module's reasons to change.
    """
    by_file = {str(p.relative_to(SRC)): module_of(p.relative_to(SRC)) for p in paths}
    out = subprocess.run(["git", "log", "--first-parent", f"--since={days} days ago", "--name-only",
                          "--format=format:@@", "--", str(SRC)], capture_output=True, text=True).stdout
    commits: list[set[str]] = []
    for block in out.split("@@"):
        files = {f.strip().removeprefix(str(SRC) + "/") for f in block.splitlines() if f.strip().endswith(".py")}
        files = {f for f in files if f in by_file}
        if files and len(files) <= bulk:
            commits.append(files)
    pairs: dict[tuple[str, str], int] = defaultdict(int)
    changed: dict[str, int] = defaultdict(int)
    for files in commits:
        for f in files:
            changed[f] += 1
        fs = sorted(files)
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                if by_file[a] == by_file[b]:
                    pairs[(a, b)] += 1
    parent = {f: f for f in changed}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (a, b), n in pairs.items():
        if n >= together:
            parent[find(a)] = find(b)
    groups: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for f in changed:
        groups[by_file[f]][find(f)].append(f)
    out: dict[str, dict] = {}
    for mod, g in groups.items():
        # A group that changed only once is one delivery, not yet a reason that recurs.
        real = [sorted(x) for x in g.values() if sum(changed[f] for f in x) >= 2]
        out[mod] = {"reasons": len(real), "reason_files": sorted(real, key=len, reverse=True),
                    "changes": sum(changed[f] for x in g.values() for f in x)}
    return out


def file_cohesion(path: Path, small: int = 40) -> dict:
    """How many separate jobs one large file seems to hold (Clean Code's cohesion test).

    The file's top-level functions, classes and names are joined when one uses
    another. Groups that never use each other are separate jobs; groups under
    ``small`` lines (a lone constant, a tiny helper) are not counted as jobs.
    """
    tree = ast.parse(path.read_text())
    defs: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(t, ast.Name):
                    defs[t.id] = node
    parent = {n: n for n in defs}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for name, node in defs.items():
        for sub in ast.walk(node):
            used = sub.id if isinstance(sub, ast.Name) else sub.attr if isinstance(sub, ast.Attribute) else None
            if used in defs and used != name:
                parent[find(used)] = find(name)
    groups: dict[str, list[str]] = defaultdict(list)
    for n in defs:
        groups[find(n)].append(n)
    size = lambda names: sum((defs[n].end_lineno or defs[n].lineno) - defs[n].lineno + 1 for n in names)  # noqa: E731
    jobs = sorted((g for g in groups.values() if size(g) >= small), key=size, reverse=True)
    return {"file_jobs": len(jobs), "job_groups": [{"lines": size(g), "names": sorted(g)[:8]} for g in jobs]}


def job_signals(mod: str, reasons: dict[str, dict], paths: list[Path]) -> dict:
    """The three further signs of more than one job: the sentence, the history, the big files."""
    sentence = job_sentence(mod)
    r = reasons.get(mod, {"reasons": 0, "reason_files": [], "changes": 0})
    big = []
    for path in paths:
        rel = path.relative_to(SRC)
        if module_of(rel) == mod and path.read_text().count("\n") > BIG_FILE:
            big.append({"file": str(rel), **file_cohesion(path)})
    return {"sentence": sentence, "mixed_words": mixed_words(sentence), "reasons": r["reasons"],
            "reason_files": r["reason_files"], "changes": r["changes"],
            "file_jobs": max((b["file_jobs"] for b in big), default=0), "big_files": big}


def does_one_job(r: dict) -> bool:
    """A module does one job when the signs agree: one part, a stated job, at most one
    reason to change, and no large file holding several jobs. An "and" in the sentence
    is shown as a warning only: many a command "reads its arguments and runs"."""
    return (r["parts"] == 1 and r["stated"]
            and r.get("reasons", 0) <= 1 and r.get("file_jobs", 0) <= 1)


def extra_jobs(r: dict) -> int:
    """The jobs a module does beyond its one: the most groups any of the three signs finds, less one.

    The total of all jobs says nothing: ten one-job modules and one ten-job module
    both have ten. What breaks the rule is a job beyond the first (owner, 18 Dec).
    """
    return max(r["parts"], r.get("reasons", 0), r.get("file_jobs", 0), 1) - 1


def one_job_share(rows: list[dict]) -> float:
    """The share of the code, by lines, in modules that do one job and say which.

    Counted by lines, not by modules: a hundred small files that each do one job
    must not hide one large package that does eight (owner, 18 Dec).
    """
    total = sum(r["lines"] for r in rows)
    return round(100 * sum(r["lines"] for r in rows if does_one_job(r)) / max(total, 1), 1)


SHORT_FUNC = 20  # Clean Code ch. 3: functions "hardly ever 20 lines long"
MANY_ARGS = 3  # Clean Code ch. 3: more than three arguments needs a very special reason
_ABSTRACT_BASES = {"Protocol", "ABC", "ABCMeta"}
# The default profile "clean" grades what is plainly too much, twice the books' ideal: CC over 10,
# a body over 40 lines, or over 5 arguments (owner, 18 Dec). The ideal (20 lines, 3 arguments) is
# shown as the target; the profile tightens toward it once a grade reaches B.
TOO_LONG, TOO_MANY_ARGS = 40, 5
CLEAR_SDP = 0.25  # an SDP break counts when the instability gap is at least this


def too_big(f: dict) -> bool:
    return f["cc"] > 10 or f.get("body", 0) > TOO_LONG or f.get("args", 0) > TOO_MANY_ARGS


def function_shape(path: Path) -> tuple[dict[int, dict], int, int]:
    """Per function start line: its body length, arguments and flag arguments; and the file's
    classes, all and abstract (a Protocol, an ABC, or one with an abstract method)."""
    tree = ast.parse(path.read_text())
    shapes: dict[int, dict] = {}
    classes = abstract = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            classes += 1
            bases = {b.id if isinstance(b, ast.Name) else b.attr if isinstance(b, ast.Attribute) else "" for b in node.bases}
            marked = any(isinstance(dd, (ast.Name, ast.Attribute)) and getattr(dd, "id", getattr(dd, "attr", "")) == "abstractmethod"
                         for f in node.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) for dd in f.decorator_list)
            abstract += bool(bases & _ABSTRACT_BASES or marked)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        a = node.args
        params = [*a.posonlyargs, *a.args, *a.kwonlyargs]
        if params and params[0].arg in ("self", "cls"):
            params = params[1:]
        defaults = [*([None] * (len(a.posonlyargs) + len(a.args) - len(a.defaults))), *a.defaults, *a.kw_defaults]
        allp = [*a.posonlyargs, *a.args, *a.kwonlyargs]
        flags = sum(1 for prm, dv in zip(allp, defaults)
                    if (isinstance(dv, ast.Constant) and isinstance(dv.value, bool))
                    or (isinstance(prm.annotation, ast.Name) and prm.annotation.id == "bool"))
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                and isinstance(body[0].value.value, str):
            body = body[1:] or body
        shapes[node.lineno] = {"args": len(params), "flags": flags,
                               "body": node.end_lineno - body[0].lineno + 1 if body else 0}
    return shapes, classes, abstract


def stability_breaks(edges: dict[tuple[str, str], int], inst: dict[str, float | None]) -> list[dict]:
    """Imports that break the stable-dependencies principle (Clean Architecture ch. 14): a module
    leaning on one less stable than itself, so the stable one must change when the other does."""
    out = []
    for (a, b), n in sorted(edges.items()):
        ia, ib = inst.get(a), inst.get(b)
        if ia is not None and ib is not None and ib > ia:
            out.append({"from": a, "to": b, "imports": n, "from_I": ia, "to_I": ib, "gap": round(ib - ia, 2)})
    return out


def delivery_history(trace: Path, days: int = 30) -> dict[str, dict]:
    """Per module, what deliveries that touched it went through in the last days, read from
    dev-org's own trace: the issues, the attempts, the issues merged, the conflicts handed back,
    and the attempts that ended without a ready pull request."""
    since = datetime.now(UTC).timestamp() - days * 86400
    files: dict[str, set[str]] = defaultdict(set)
    attempts: dict[str, int] = defaultdict(int)
    merged_prs: set[str] = set()
    pr_task: dict[str, str] = {}
    conflicts: dict[str, int] = defaultdict(int)
    failed: dict[str, int] = defaultdict(int)
    if not trace.exists():
        return {}
    for line in trace.open(errors="ignore"):
        if '"task_id": "t-GH-' not in line and '"pr.merged"' not in line and '"merge.conflict_returned"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        try:
            when = datetime.fromisoformat(e["occurred_at"]).timestamp()
        except (KeyError, ValueError):
            continue
        if when < since:
            continue
        task, kind, p = e.get("task_id", ""), e.get("event_type", ""), e.get("payload") or {}
        if kind in ("task.progress", "delivery.kept_aborted_work", "rebase.handed_back"):
            files[task].update(f for f in p.get("files") or [] if isinstance(f, str))
        elif kind == "pr.merged":
            merged_prs.add(str(p.get("pr")))
        elif kind == "merge.conflict_returned":  # names the files that clashed, not the issue
            for f in {h for h in p.get("hunks") or [] if isinstance(h, str) and h.startswith("src/dev_org/")}:
                conflicts[module_of(Path(f).relative_to("src/dev_org"))] += 1
        if kind == "delivery.ended":  # every attempt ends once, with or without a pull request
            attempts[task] += 1
            if p.get("pr"):
                pr_task[str(p["pr"])] = task
            if not p.get("pr_opened") or p.get("partial"):
                failed[task] += 1
    merged = {pr_task[pr] for pr in merged_prs if pr in pr_task}
    out: dict[str, dict] = defaultdict(lambda: {"issues": 0, "attempts": 0, "merged": 0, "conflicts": 0, "failed": 0})
    for task, fs in files.items():
        mods = {module_of(Path(f).relative_to("src/dev_org")) for f in fs
                if f.startswith("src/dev_org/") and f.endswith(".py") and "/tests/" not in f}
        for mod in mods:
            o = out[mod]
            o["issues"] += 1
            o["attempts"] += attempts.get(task, 0)
            o["merged"] += task in merged
            o["failed"] += failed.get(task, 0)
    for mod, n in conflicts.items():
        out[mod]["conflicts"] = n
    return dict(out)


def findings(x: dict) -> int:
    """The findings a module holds, as the grades count them: functions too big, extra jobs,
    imports up the layers, clear leans on a less stable module, a cycle, the zone of pain."""
    return (x.get("too_big", 0) + x.get("extra_jobs", 0) + x.get("upward_imports", 0) + x.get("sdp_clear", 0)
            + int(bool(x.get("in_cycle"))) + int(bool(x.get("in_pain"))))


def hotspots(modules: list[dict]) -> list[dict]:
    """Modules ranked as the cleanup groomer ranks them: findings times changes on main, so bad
    code that keeps changing comes first and bad code nobody touches comes last (Tornhill,
    Your Code as a Crime Scene)."""
    rows = []
    for x in modules:
        f = findings(x)
        if not f:
            continue
        rows.append({"module": x["module"], "layer": x["layer"], "findings": f, "changes": x.get("changes", 0),
                     "score": f * max(x.get("changes", 0), 1), **(x.get("deliveries") or {})})
    return sorted(rows, key=lambda r: (-r["score"], -r["findings"]))


def grade(value: float, cuts: tuple[float, float, float, float], higher_better: bool = False) -> str:
    for letter, cut in zip("ABCD", cuts):
        if (value >= cut) if higher_better else (value <= cut):
            return letter
    return "E"


def snapshot(root: Path, rel_base: Path) -> dict:
    """Complexity, size and suppressions for one source tree (used for history)."""
    rad = radon(root)
    cc, long_f, lines, big, noqa = [], 0, 0, 0, 0
    for path in source_files(root):
        text = path.read_text()
        n = text.count("\n")
        lines += n
        big += n > BIG_FILE
        noqa += noqa_count(text)
        for f in functions(rad.get(str(path), [])):
            cc.append(f["complexity"])
            long_f += (f["endline"] - f["lineno"] + 1) > LONG_FUNC
    return {"functions": len(cc), "cc_mean": round(statistics.mean(cc), 2), "cc_max": max(cc),
            "over_10": sum(c > 10 for c in cc), "over_20": sum(c > 20 for c in cc),
            "lines": lines, "files_over_800": big, "functions_over_80": long_f, "noqa": noqa}


def history(days: int) -> list[dict]:
    log = subprocess.run(["git", "log", "--first-parent", "--format=%H %cI", "HEAD"],
                         capture_output=True, text=True, check=True).stdout.split("\n")
    per_day: dict[str, str] = {}
    for line in log:
        if line:
            sha, when = line.split()
            per_day.setdefault(when[:10], sha)  # newest first: first seen is the day's last
    out = []
    for day in sorted(per_day)[-days:]:
        sha = per_day[day]
        with tempfile.TemporaryDirectory() as tmp:
            arch = subprocess.run(["git", "archive", sha, "src/dev_org"], capture_output=True, check=True).stdout
            tar = Path(tmp) / "a.tar"
            tar.write_bytes(arch)
            with tarfile.open(tar) as t:
                t.extractall(tmp, filter="data")
            snap = snapshot(Path(tmp) / "src/dev_org", Path(tmp))
        out.append({"day": day, "commit": sha[:8], **snap})
        print("history", day, sha[:8], snap, file=sys.stderr)
    return out


def main() -> None:
    out_path = Path(sys.argv[1])
    cov_path = Path(sys.argv[sys.argv.index("--cov") + 1]) if "--cov" in sys.argv else None
    hist_days = int(sys.argv[sys.argv.index("--history") + 1]) if "--history" in sys.argv else 0
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

    rad = radon(SRC)
    cov = json.loads(cov_path.read_text())["files"] if cov_path and cov_path.exists() else None

    files, funcs = [], []
    mods: dict[str, dict] = defaultdict(lambda: {"files": 0, "lines": 0, "cc": [], "long": 0, "big_files": 0,
                                                 "big_lines": 0, "noqa": 0, "stmts": 0, "covered": 0,
                                                 "branches": 0, "branches_cov": 0, "cov_files": 0,
                                                 "classes": 0, "abstract": 0, "over_short": 0, "many_args": 0, "too_big": 0,
                                                 "flag_args": 0})
    paths = source_files(SRC)
    known = {module_of(p.relative_to(SRC)) for p in paths}
    edges: dict[tuple[str, str], int] = defaultdict(int)
    edges_top: dict[tuple[str, str], int] = defaultdict(int)
    file_graph: dict[str, set[str]] = defaultdict(set)
    rule_breaks: list[str] = []

    for path in paths:
        rel = path.relative_to(SRC)
        mod = module_of(rel)
        text = path.read_text()
        n = text.count("\n")
        nq = noqa_count(text)
        m = mods[mod]
        m["files"] += 1; m["lines"] += n; m["noqa"] += nq
        if n > BIG_FILE:
            m["big_files"] += 1; m["big_lines"] += n
        fcc = []
        shapes, ncls, nabs = function_shape(path)
        m["classes"] += ncls; m["abstract"] += nabs
        for f in functions(rad.get(str(path), [])):
            length = f["endline"] - f["lineno"] + 1
            name = (f.get("classname") + "." if f.get("classname") else "") + f["name"]
            shape = shapes.get(f["lineno"], {"args": 0, "flags": 0, "body": length})
            funcs.append({"module": mod, "file": str(path), "line": f["lineno"], "name": name,
                          "cc": f["complexity"], "length": length, **shape})
            m["over_short"] += shape["body"] > SHORT_FUNC
            m["many_args"] += shape["args"] > MANY_ARGS
            m["flag_args"] += shape["flags"]
            m["too_big"] += too_big(funcs[-1])
            fcc.append(f["complexity"]); m["cc"].append(f["complexity"])
            m["long"] += length > LONG_FUNC
        c = None
        if cov is not None:
            c = cov.get(str(path)) or cov.get(str(path.resolve()))
            if c:
                s = c["summary"]
                m["stmts"] += s["num_statements"]; m["covered"] += s["covered_lines"]
                m["branches"] += s.get("num_branches", 0); m["branches_cov"] += s.get("covered_branches", 0)
                m["cov_files"] += 1
        files.append({"file": str(path), "module": mod, "lines": n, "noqa": nq,
                      "cc_sum": sum(fcc), "cc_max": max(fcc, default=0),
                      "coverage": round(c["summary"]["percent_covered"], 1) if c else None})
        dotted = "dev_org." + ".".join(rel.with_suffix("").parts).removesuffix(".__init__")
        for target, top in imports(path, rel):
            if dotted == "dev_org.core" or mod.startswith("core"):
                if any(target == f or target.startswith(f + ".") for f in FORBIDDEN["core"]):
                    rule_breaks.append(f"{path}: core imports {target}")
            if mod == "providers" and any(target == f or target.startswith(f + ".") for f in FORBIDDEN["providers"]):
                rule_breaks.append(f"{path}: providers imports {target}")
            tm = target_module(target, known)
            if tm and tm != mod:
                edges[(mod, tm)] += 1
                if top:
                    edges_top[(mod, tm)] += 1
            if top:
                file_graph[dotted].add(target)

    # File-level cycles over top-level imports, as tests/test_architecture.py counts them.
    file_nodes = set(file_graph)
    fg = {k: {t for t in v if t in file_nodes} for k, v in file_graph.items()}
    file_cycles = sccs(fg)

    def graph_of(e):
        g: dict[str, set[str]] = defaultdict(set)
        for (a, b) in e:
            g[a].add(b)
        return g

    cycles_all = sccs(graph_of(edges))
    cycles_top = sccs(graph_of(edges_top))
    in_cycle = {m for c in cycles_all for m in c}

    fan_in: dict[str, set] = defaultdict(set)
    fan_out: dict[str, set] = defaultdict(set)
    for (a, b) in edges:
        fan_out[a].add(b); fan_in[b].add(a)

    upward = []
    for (a, b), n in sorted(edges.items()):
        la, lb = layer_of(a), layer_of(b)
        if RANK[lb] > RANK[la]:
            upward.append({"from": a, "to": b, "from_layer": la, "to_layer": lb, "imports": n})

    layer_edges: dict[tuple[str, str], int] = defaultdict(int)
    for (a, b), n in edges.items():
        la, lb = layer_of(a), layer_of(b)
        if la != lb:
            layer_edges[(la, lb)] += n

    def cov_pct(m):
        tot = m["stmts"] + m["branches"]
        return round(100 * (m["covered"] + m["branches_cov"]) / tot, 1) if tot and m["cov_files"] else None

    resp = responsibility(paths)
    reasons = change_reasons(paths)
    modules = []
    for name, m in sorted(mods.items()):
        ce, ca = len(fan_out[name]), len(fan_in[name])
        cc = m["cc"] or [0]
        modules.append({
            "module": name, "layer": layer_of(name), "files": m["files"], "lines": m["lines"],
            "functions": len(m["cc"]), "cc_max": max(cc), "cc_mean": round(statistics.mean(cc), 2),
            "cc_sum": sum(m["cc"]), "over_10": sum(c > 10 for c in m["cc"]), "over_20": sum(c > 20 for c in m["cc"]),
            "functions_over_80": m["long"], "files_over_800": m["big_files"], "noqa": m["noqa"],
            "fan_in": ca, "fan_out": ce, "instability": round(ce / (ca + ce), 2) if ca + ce else None,
            "upward_imports": sum(u["imports"] for u in upward if u["from"] == name),
            "in_cycle": name in in_cycle, "coverage": cov_pct(m),
            "parts": resp[name]["parts"], "stated": resp[name]["stated"], "part_files": resp[name]["part_files"],
            **job_signals(name, reasons, paths),
        })

    for x in modules:
        x["extra_jobs"] = extra_jobs(x)
        m = mods[x["module"]]
        x["functions_over_20_lines"], x["many_args"], x["flag_args"] = m["over_short"], m["many_args"], m["flag_args"]
        x["classes"], x["abstract_classes"] = m["classes"], m["abstract"]
        x["abstractness"] = round(m["abstract"] / m["classes"], 2) if m["classes"] else 0.0
        x["distance"] = (round(abs(x["abstractness"] + x["instability"] - 1), 2)
                         if x["instability"] is not None else None)
    trace = Path(sys.argv[sys.argv.index("--trace") + 1]) if "--trace" in sys.argv else (
        Path.home() / ".config/dev-org/follow.jsonl")
    shipped = delivery_history(trace)
    for x in modules:
        x["deliveries"] = shipped.get(x["module"])
    sdp = stability_breaks(edges, {x["module"]: x["instability"] for x in modules})
    for x in modules:
        x["sdp_breaks"] = sum(1 for b in sdp if b["from"] == x["module"])
        x["sdp_clear"] = sum(1 for b in sdp if b["from"] == x["module"] and b["gap"] >= CLEAR_SDP)
        x["too_big"] = mods[x["module"]]["too_big"]
        # The zone of pain (Clean Architecture ch. 14): stable and concrete, so hard to change, and
        # it matters only where the module does change. A plain leaf that never changes is fine.
        x["in_pain"] = bool(x["distance"] is not None and x["distance"] > 0.7 and x["instability"] < 0.3
                            and x["fan_in"] >= 3 and x["changes"] >= 5)

    layers = []
    for layer in sorted(RANK, key=lambda x: (RANK[x], x)):
        ms = [mods[x["module"]] for x in modules if x["layer"] == layer]
        rows = [x for x in modules if x["layer"] == layer]
        if not ms:
            continue
        cc = [c for m in ms for c in m["cc"]]
        lines = sum(m["lines"] for m in ms)
        big = sum(m["big_lines"] for m in ms)
        agg = {k: sum(m[k] for m in ms) for k in ("stmts", "covered", "branches", "branches_cov", "cov_files")}
        cv = cov_pct(agg)
        ups = sum(u["imports"] for u in upward if u["from_layer"] == layer)
        cyc = sum(1 for r in rows if r["in_cycle"])
        share10 = 100 * sum(c > 10 for c in cc) / max(len(cc), 1)
        big_share = 100 * sum(r["too_big"] for r in rows) / max(len(cc), 1)
        pain = sum(r["in_pain"] for r in rows)
        sdpc = sum(r["sdp_clear"] for r in rows)
        g = {
            "complexity": grade(big_share, (2, 4, 7, 12)),
            "coupling": grade(ups + cyc + pain + sdpc, (0, 2, 5, 10)),
            "coverage": grade(cv, (90, 80, 70, 60), higher_better=True) if cv is not None else None,
            "size": grade(100 * big / max(lines, 1), (0, 10, 25, 50)),
            "responsibility": grade(sum(extra_jobs(r) for r in rows), (0, 2, 5, 10)),
        }
        letters = [v for v in g.values() if v]
        overall = "ABCDE"[min(4, int(statistics.mean("ABCDE".index(v) for v in letters) + 0.5))]
        layers.append({
            "layer": layer, "rank": RANK[layer], "modules": len(ms), "lines": lines, "functions": len(cc),
            "cc_mean": round(statistics.mean(cc), 2) if cc else 0, "cc_max": max(cc, default=0),
            "over_10": sum(c > 10 for c in cc), "over_20": sum(c > 20 for c in cc), "share_over_10": round(share10, 1),
            "too_big": sum(r["too_big"] for r in rows), "share_too_big": round(big_share, 1),
            "in_pain": pain, "sdp_clear": sdpc,
            "functions_over_80": sum(m["long"] for m in ms), "files_over_800": sum(m["big_files"] for m in ms),
            "lines_in_big_files": big, "noqa": sum(m["noqa"] for m in ms), "upward_imports": ups,
            "modules_in_cycles": cyc, "coverage": cv, "grades": g, "grade": overall,
            "one_job": sum(does_one_job(r) for r in rows), "one_job_share": one_job_share(rows),
            "extra_jobs": sum(extra_jobs(r) for r in rows), "modules_with_extra": sum(extra_jobs(r) > 0 for r in rows),
            "many_parts": sum(r["parts"] > 1 for r in rows), "stated": sum(r["stated"] for r in rows),
            "many_reasons": sum(r["reasons"] > 1 for r in rows), "mixed": sum(bool(r["mixed_words"]) for r in rows),
            "split_files": sum(b["file_jobs"] > 1 for r in rows for b in r["big_files"]),
        })

    allcc = [f["cc"] for f in funcs]
    total_lines = sum(f["lines"] for f in files)
    big_files = sorted([f for f in files if f["lines"] > BIG_FILE], key=lambda f: -f["lines"])
    totcov = None
    if cov is not None:
        agg = {k: sum(mods[m][k] for m in mods) for k in ("stmts", "covered", "branches", "branches_cov", "cov_files")}
        totcov = cov_pct(agg)
    sys_grades = {
        "complexity": grade(100 * sum(map(too_big, funcs)) / len(funcs), (2, 4, 7, 12)),
        "coupling": grade(sum(u["imports"] for u in upward) + len(in_cycle) + sum(x["in_pain"] for x in modules)
                          + sum(x["sdp_clear"] for x in modules), (0, 2, 5, 10)),
        "coverage": grade(totcov, (90, 80, 70, 60), higher_better=True) if totcov is not None else None,
        "size": grade(100 * sum(f["lines"] for f in big_files) / total_lines, (0, 10, 25, 50)),
        "responsibility": grade(sum(extra_jobs(x) for x in modules), (0, 2, 5, 10)),
    }
    letters = [v for v in sys_grades.values() if v]
    result = {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": head,
        "scope": "src/dev_org, tests/ folders left out",
        "how": {
            "complexity": "radon cc (cyclomatic), functions, methods and closures",
            "imports": "ast over every dev_org import outside TYPE_CHECKING blocks; lazy (in-function) imports counted, and also kept apart as top-level-only",
            "modules": "a top-level package or file of src/dev_org; inside core and commands, each file or folder",
            "layers": "rank order state/support 0, policy/core-common 1, agents/gateway/machines 2, core 3, service 4, commands/tui/voice/api 5; an import to a higher rank is upward",
            "coverage": "coverage.py line+branch over tests/ and src/dev_org/entries/tui/tests" if cov is not None else "not measured",
            "grades": "complexity: share of functions too big, CC over 10 or a body over 40 lines or over 5 arguments (A<=2%,B<=4,C<=7,D<=12,E); coupling: upward imports + modules in cycles + modules in the zone of pain + SDP breaks with an instability gap of 0.25 or more (A 0,B<=2,C<=5,D<=10,E); coverage (A>=90,B>=80,C>=70,D>=60,E); size: share of lines in files over 800 (A 0,B<=10%,C<=25,D<=50,E); responsibility: extra jobs, the jobs modules do beyond one each (A 0,B<=2,C<=5,D<=10,E); shown as the target, not graded: a body over 20 lines, over 3 arguments, flag arguments (Clean Code ch. 3); overall: mean of the letters, a half rounded toward worse",
        },
        "system": {
            "files": len(files), "lines": total_lines, "modules": len(modules), "functions": len(allcc),
            "cc_mean": round(statistics.mean(allcc), 2), "cc_median": statistics.median(allcc), "cc_max": max(allcc),
            "over_10": sum(c > 10 for c in allcc), "over_20": sum(c > 20 for c in allcc),
            "functions_over_80": sum(f["length"] > LONG_FUNC for f in funcs),
            "files_over_800": len(big_files), "lines_in_big_files": sum(f["lines"] for f in big_files),
            "noqa": sum(f["noqa"] for f in files), "coverage": totcov,
            "module_cycles_all_imports": cycles_all, "module_cycles_top_level": cycles_top,
            "file_cycles_top_level": file_cycles,
            "upward_imports": sum(u["imports"] for u in upward), "upward_edges": len(upward),
            "one_job": sum(does_one_job(m) for m in modules), "one_job_share": one_job_share(modules),
            "extra_jobs": sum(extra_jobs(m) for m in modules), "modules_with_extra": sum(extra_jobs(m) > 0 for m in modules),
            "many_parts": sum(m["parts"] > 1 for m in modules), "stated": sum(m["stated"] for m in modules),
            "many_reasons": sum(m["reasons"] > 1 for m in modules), "mixed": sum(bool(m["mixed_words"]) for m in modules),
            "split_files": sum(b["file_jobs"] > 1 for m in modules for b in m["big_files"]),
            "enforced_rule_breaks": rule_breaks,
            "functions_over_20_lines": sum(f["body"] > SHORT_FUNC for f in funcs),
            "many_args": sum(f["args"] > MANY_ARGS for f in funcs), "flag_args": sum(f["flags"] for f in funcs),
            "sdp_breaks": len(sdp), "sdp_clear": sum(x["sdp_clear"] for x in modules),
            "too_big": sum(map(too_big, funcs)), "share_too_big": round(100 * sum(map(too_big, funcs)) / len(funcs), 1),
            "modules_in_cycles": len(in_cycle), "zone_of_pain": [x["module"] for x in modules if x["in_pain"]],
            "mean_distance": round(statistics.mean(x["distance"] for x in modules if x["distance"] is not None), 2),
            "grades": sys_grades,
            "grade": "ABCDE"[min(4, int(statistics.mean("ABCDE".index(v) for v in letters) + 0.5))],
        },
        "layers": layers,
        "modules": modules,
        "upward": upward,
        "layer_edges": [{"from": a, "to": b, "imports": n} for (a, b), n in sorted(layer_edges.items())],
        "worst_functions": sorted(funcs, key=lambda f: -f["cc"])[:40],
        "longest_functions": sorted(funcs, key=lambda f: -f["length"])[:20],
        "most_args": sorted(funcs, key=lambda f: (-f["args"], -f["flags"]))[:20],
        "sdp": sorted(sdp, key=lambda b: (-b["gap"], -b["imports"])),
        "hotspots": hotspots(modules),
        "big_files": big_files,
        "files": sorted(files, key=lambda f: -f["lines"]),
        "history": history(hist_days) if hist_days else [],
    }
    out_path.write_text(json.dumps(result, indent=1))
    print(json.dumps(result["system"], indent=1)[:3000])


if __name__ == "__main__":
    main()
