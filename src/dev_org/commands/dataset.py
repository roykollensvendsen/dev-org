"""Export the trace as a shareable dataset without private data (issue #1798).

``dev-org dataset export --since <date> --out <folder>`` reads the trace
(``follow.jsonl``) and writes ``events.jsonl``, ``issues.json``, ``prs.json``
and a ``README.md`` that documents every field. Only named fields leave:
free text is dropped, home paths are cut to repository-relative paths, and
host names, addresses, e-mail addresses and tokens become stable pseudonyms
or vanish. The same trace and arguments give byte-identical files.
"""

from __future__ import annotations

import json
import re
import socket
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_shell, settings

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable

SCHEMA_VERSION = "dev-org.dataset.v1"

_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_TOKEN = re.compile(r"\b(?:gh[pousr]_\w{10,}|github_pat_\w{10,}|sk-[\w-]{10,}|xox[abp]-[\w-]{10,})")
_HOST = re.compile(
    r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:local|lan|internal|home|com|net|org|io)\b", re.IGNORECASE
)
#: A parallel coverage file carries its machine's name: ``.coverage.<host>.pid<n>``.
_COVERAGE_HOST = re.compile(r"(?<=\.coverage\.)[^/\s\"']+?(?=\.pid\d+)")
#: A shorter known name would match inside ordinary words.
_MIN_HOST = 4
_HOME = re.compile(r"(?:/home|/Users|/root)(?:/[^\s\"']*)?")
#: A working copy under dev-org's state: everything after it is repository-relative.
_WORKSPACE = re.compile(r"/work/[^/]+/[^/]+/(.+)$")
_ISSUE = re.compile(r"GH-(\d+)$")
#: A kept word is at most this long; anything longer is free text.
_SHORT = 64
_NODE_KEYS = ("node", "host", "hostname")
_FILE_KEYS = ("files", "files_touched", "changed_files", "paths")
_OUTCOME_KEYS = ("outcome", "result", "status", "conclusion")
_DURATION_KEYS = ("duration_s", "elapsed_s", "seconds")
_PR_KEYS = ("pr_number", "pr")

FIELDS = {
    "event_type": "the kind of event, as dev-org names it (for example attempt.started)",
    "time": "when the event happened, ISO 8601 in UTC",
    "issue": "the GitHub issue number the event is about, or null",
    "attempt": "the attempt id: one try at delivering one issue, or null",
    "engine": "the engine or source that wrote the event (for example claude-code)",
    "model": "the language model the engine ran, or null",
    "outcome": "the event's outcome or status word, or null",
    "duration_s": "the duration the event reports, in seconds, or null",
    "files": "files touched, as paths relative to the repository",
    "node": "the machine the event ran on, as a stable pseudonym (node-1)",
    "pr": "the pull request number the event names, or null",
}


@dataclass
class Scrubber:
    """Replace private values with stable pseudonyms and count each removal."""

    removed: Counter[str] = field(default_factory=Counter)
    #: Machine names known to be private: found anywhere in kept text, they become pseudonyms.
    hosts: set[str] = field(default_factory=set)
    _names: dict[str, dict[str, str]] = field(default_factory=dict)
    _pattern: tuple[tuple[str, ...], re.Pattern[str]] | None = None

    def pseudonym(self, kind: str, prefix: str, value: str) -> str:
        """The same value always gets the same name, numbered in order of first sight."""
        names = self._names.setdefault(kind, {})
        if value not in names:
            names[value] = f"{prefix}-{len(names) + 1}"
        return names[value]

    def text(self, value: str) -> str:
        """A kept string with every address, e-mail, token and home path taken out."""
        value = self._sub(_TOKEN, "token", value, lambda _: "[token]")
        value = self._sub(_EMAIL, "email", value, lambda m: self.pseudonym("email", "person", m))
        value = self._sub(_IP, "ip_address", value, lambda m: self.pseudonym("node", "node", m))
        value = self._sub(_HOST, "host_name", value, lambda m: self.pseudonym("node", "node", m))
        value = self._sub(_COVERAGE_HOST, "host_name", value, lambda m: self.pseudonym("node", "node", m))
        if self.hosts:
            value = self._sub(
                self._known(), "host_name", value, lambda m: self.pseudonym("node", "node", m.lower())
            )
        return self._sub(_HOME, "home_path", value, lambda _: "[path]")

    def _known(self) -> re.Pattern[str]:
        """One pattern for every known machine name, built again only when the names change."""
        names = tuple(sorted(self.hosts, key=lambda h: (-len(h), h)))
        if self._pattern is None or self._pattern[0] != names:
            self._pattern = (names, re.compile("|".join(map(re.escape, names)), re.IGNORECASE))
        return self._pattern[1]

    def _sub(self, pattern: re.Pattern[str], kind: str, value: str, name: Callable[[str], str]) -> str:
        def one(match: re.Match[str]) -> str:
            self.removed[kind] += 1
            return name(match.group(0))

        return pattern.sub(one, value)

    def path(self, value: str) -> str | None:
        """A path made repository-relative, or None when it cannot be."""
        if not value.startswith("/"):
            return self.text(value)
        self.removed["home_path"] += 1
        match = _WORKSPACE.search(value)
        return self.text(match.group(1)) if match else None

    def node(self, value: str) -> str:
        """A machine's name or address as its stable pseudonym."""
        self.removed["host_name"] += 1
        if len(value) >= _MIN_HOST:
            self.hosts.add(value)
        return self.pseudonym("node", "node", value)


def _first(payload: dict[str, object], keys: Iterable[str]) -> object:
    return next((payload[k] for k in keys if payload.get(k) is not None), None)


def _issue(event: dict[str, object]) -> int | None:
    for key in ("external_id", "task_id"):
        match = _ISSUE.search(str(event.get(key) or ""))
        if match:
            return int(match.group(1))
    return None


def _number(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _short(scrub: Scrubber, value: object) -> str | None:
    """A short word kept through the scrubber; long free text is dropped."""
    if not isinstance(value, str | int | float) or isinstance(value, bool):
        return None
    text = str(value)
    if len(text) > _SHORT or " " in text.strip():
        scrub.removed["free_text"] += 1
        return None
    return scrub.text(text)


def _files(scrub: Scrubber, payload: dict[str, object]) -> list[str]:
    raw = _first(payload, _FILE_KEYS)
    items = raw if isinstance(raw, list) else []
    kept = (scrub.path(str(item)) for item in items)
    return sorted({p for p in kept if p})


def _duration(payload: dict[str, object]) -> float | None:
    value = _first(payload, _DURATION_KEYS)
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


_KEPT_PAYLOAD = {
    *_NODE_KEYS,
    *_FILE_KEYS,
    *_OUTCOME_KEYS,
    *_DURATION_KEYS,
    *_PR_KEYS,
    "model",
    "engine",
    "attempt_id",
}


def export_event(scrub: Scrubber, event: dict[str, object]) -> dict[str, object]:
    """One trace event reduced to the dataset's named fields, scrubbed."""
    raw = event.get("payload")
    payload: dict[str, object] = raw if isinstance(raw, dict) else {}
    dropped = [k for k in payload if k not in _KEPT_PAYLOAD and isinstance(payload[k], str)]
    scrub.removed["free_text"] += len(dropped)
    node = _first(payload, _NODE_KEYS)
    return {
        "event_type": _short(scrub, event.get("event_type")),
        "time": _short(scrub, event.get("occurred_at")),
        "issue": _issue(event),
        "attempt": _short(scrub, event.get("attempt_id") or payload.get("attempt_id")),
        "engine": _short(scrub, payload.get("engine") or event.get("source")),
        "model": _short(scrub, payload.get("model")),
        "outcome": _short(scrub, _first(payload, _OUTCOME_KEYS)),
        "duration_s": _duration(payload),
        "files": _files(scrub, payload),
        "node": scrub.node(str(node)) if node is not None else None,
        "pr": _number(_first(payload, _PR_KEYS)),
    }


def read_events(trace: Path, since: str) -> list[dict[str, object]]:
    """The trace's events at or after ``since``, in time order; unreadable lines are skipped."""
    events = []
    for line in trace.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and str(event.get("occurred_at") or "") >= since:
            events.append(event)
    return sorted(events, key=lambda e: str(e.get("occurred_at")))


def _issues(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    events: Counter[int] = Counter()
    attempts: dict[int, set[str]] = {}
    times: dict[int, list[str]] = {}
    for row in rows:
        number = row["issue"]
        if not isinstance(number, int):
            continue
        events[number] += 1
        attempts.setdefault(number, set()).update([str(row["attempt"])] if row["attempt"] else [])
        times.setdefault(number, []).append(str(row["time"]))
    return [
        {
            "issue": n,
            "events": events[n],
            "attempts": len(attempts[n]),
            "first": times[n][0],
            "last": times[n][-1],
        }
        for n in sorted(events)
    ]


def _prs(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    by: dict[int, dict[str, object]] = {}
    for row in rows:
        number = row["pr"]
        if not isinstance(number, int):
            continue
        entry = by.setdefault(
            number, {"pr": number, "issue": row["issue"], "first": row["time"], "merged": False}
        )
        entry["last"] = row["time"]
        if "merged" in str(row["event_type"]):
            entry["merged"] = True
    return [e for _, e in sorted(by.items())]


def _git_dir(start: Path) -> Path | None:
    for folder in (start, *start.parents):
        dot = folder / ".git"
        if dot.is_dir():
            return dot
        if dot.is_file():
            return (folder / dot.read_text(encoding="utf-8").removeprefix("gitdir:").strip()).resolve()
    return None


def _resolve_ref(git_dir: Path, ref: str) -> str | None:
    common = git_dir / "commondir"
    roots = [git_dir]
    if common.is_file():
        roots.append((git_dir / common.read_text(encoding="utf-8").strip()).resolve())
    for root in roots:
        loose = root / ref
        if loose.is_file():
            return loose.read_text(encoding="utf-8").strip()
        packed = root / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                sha, _, name = line.partition(" ")
                if name == ref:
                    return sha
    return None


def dev_org_commit(start: Path | None = None) -> str:
    """The commit of the dev-org checkout that writes the dataset, or ``unknown``.

    Read from the git folder itself, so no program is started.
    """
    git_dir = _git_dir(start or Path(__file__).resolve().parent)
    if git_dir is None or not (git_dir / "HEAD").is_file():
        return "unknown"
    head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
    if not head.startswith("ref:"):
        return head or "unknown"
    return _resolve_ref(git_dir, head.removeprefix("ref:").strip()) or "unknown"


def _readme(since: str, commit: str, count: int, removed: Counter[str]) -> str:
    lines = [
        "# dev-org trace dataset",
        "",
        f"- Schema version: `{SCHEMA_VERSION}`",
        f"- Written by dev-org commit: `{commit}`",
        f"- Events since: `{since}`",
        f"- Events: {count}",
        "",
        "## events.jsonl",
        "",
        "One JSON object per line, in time order, with these fields:",
        "",
        *(f"- `{name}`: {text}" for name, text in FIELDS.items()),
        "",
        "## issues.json",
        "",
        "One entry per issue: `issue`, `events`, `attempts` (distinct attempt ids), `first` and `last` time.",
        "",
        "## prs.json",
        "",
        "One entry per pull request: `pr`, `issue`, `first` and `last` time, and `merged`.",
        "",
        "## Removed private data",
        "",
        "Free text is dropped; home paths, host names, IP addresses, e-mail addresses and tokens",
        "are cut or replaced by stable pseudonyms. Counts by kind:",
        "",
        *(f"- {kind}: {n}" for kind, n in sorted(removed.items())),
        "",
    ]
    return "\n".join(lines)


def _dump(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, indent=2) + "\n"


def export(trace: Path, out: Path, since: str, *, commit: str | None = None) -> Counter[str]:
    """Write the dataset for ``trace`` into ``out`` and return what was removed, by kind."""
    host = socket.gethostname().split(".")[0]
    scrub = Scrubber(hosts={host} if len(host) >= _MIN_HOST else set())
    rows = [export_event(scrub, event) for event in read_events(trace, since)]
    out.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(row, sort_keys=True, ensure_ascii=True) + "\n" for row in rows)
    (out / "events.jsonl").write_text(lines, encoding="utf-8")
    (out / "issues.json").write_text(_dump(_issues(rows)), encoding="utf-8")
    (out / "prs.json").write_text(_dump(_prs(rows)), encoding="utf-8")
    readme = _readme(since, commit or dev_org_commit(), len(rows), scrub.removed)
    (out / "README.md").write_text(readme, encoding="utf-8")
    return scrub.removed


def dataset(args: argparse.Namespace) -> int:
    """Export the trace as a dataset without private data (issue #1798).

    ``dataset export --since <date> --out <folder>`` writes events.jsonl,
    issues.json, prs.json and a README.md, then lists what it removed.
    """
    if not args.since or not args.out:
        raise cli_shell.usage(
            "dataset export needs --since and --out",
            next_step="dev-org dataset export --since 2026-12-05 --out dataset",
        )
    trace = Path(args.trace) if args.trace else settings.CONFIG_DIR / "follow.jsonl"
    if not trace.is_file():
        raise cli_shell.failed(f"there is no trace at {trace}")
    removed = export(trace, Path(args.out), args.since)
    cli_shell.result(f"dataset written to {args.out}")
    cli_shell.result("removed: " + (", ".join(f"{k} {n}" for k, n in sorted(removed.items())) or "nothing"))
    return 0
