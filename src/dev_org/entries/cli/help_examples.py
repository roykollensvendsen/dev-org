"""The examples and see-also commands of the help pages that are not written in full.

Every ``--help`` shows examples and the commands to see also (CLI-R29). A
command written in full in :mod:`dev_org.entries.commands.help` keeps its own
there; the others take their purpose and sentences from the parser, and these
two parts from here. Each example can be typed as it stands, so it gives every
option its command cannot do without.
"""

from __future__ import annotations

from typing import NamedTuple

__all__ = ["SHOWN", "Shown"]


class Shown(NamedTuple):
    """What one command's help shows: lines to type, and the commands to see also."""

    examples: tuple[str, ...]
    see_also: tuple[str, ...]


#: The two parts of each command, by its name.
SHOWN: dict[str, Shown] = {
    "api": Shown(("dev-org api serve",), ("dev-org sessions",)),
    "audit": Shown(("dev-org audit", "dev-org audit --json"), ("dev-org needs", "dev-org set-aside")),
    "backlog": Shown(
        ("dev-org backlog show 17", "dev-org backlog diff", "dev-org backlog export tasks.json"),
        ("dev-org lookup", "dev-org issue"),
    ),
    "backup": Shown(("dev-org backup", "dev-org backup --check"), ("dev-org reconstruct",)),
    "check": Shown(("dev-org check",), ("dev-org quality", "dev-org doctor")),
    "commands": Shown(("dev-org commands", "dev-org commands --json"), ("dev-org completion",)),
    "compare": Shown(("dev-org compare", "dev-org compare --json"), ("dev-org workload",)),
    "completion": Shown(("dev-org completion bash", "dev-org completion zsh"), ("dev-org commands",)),
    "cooperate": Shown(
        ('dev-org cooperate --task t-GH-77 --question "Ready?" --answer "Yes."',),
        ("dev-org message", "dev-org knowledge"),
    ),
    "deploy": Shown(("dev-org deploy hub.example.org",), ("dev-org upgrade", "dev-org doctor")),
    "diagnose": Shown(
        ("dev-org diagnose flow", "dev-org diagnose flow --json"), ("dev-org flow", "dev-org losses")
    ),
    "docs": Shown(("dev-org docs owners",), ("dev-org tests", "dev-org modules")),
    "epics-file": Shown(
        ("dev-org epics-file epics.md --dry-run", "dev-org epics-file epics.md --yes"),
        ("dev-org coverage",),
    ),
    "flow": Shown(("dev-org flow", "dev-org flow --stages"), ("dev-org stats", "dev-org diagnose")),
    "follow": Shown(("dev-org follow", "dev-org follow 13 --until merged --json"), ("dev-org log",)),
    "import": Shown(("dev-org import tasks.json",), ("dev-org backlog",)),
    "inbox": Shown(("dev-org inbox", "dev-org inbox accept 17"), ("dev-org message", "dev-org issue")),
    "interrupt": Shown(("dev-org interrupt",), ("dev-org stop", "dev-org work")),
    "keep": Shown(("dev-org keep", "dev-org keep --once"), ("dev-org start", "dev-org stop")),
    "issue": Shown(
        (
            "dev-org issue edit 17 --body-file body.md",
            'dev-org issue create --title "Show the total" --body-file body.md',
        ),
        ("dev-org issue-check",),
    ),
    "knowledge": Shown(("dev-org knowledge query",), ("dev-org lessons",)),
    "lessons": Shown(("dev-org lessons",), ("dev-org knowledge", "dev-org losses")),
    "lookup": Shown(
        ("dev-org lookup issue 17", "dev-org lookup pr 18 --json"), ("dev-org backlog", "dev-org show")
    ),
    "losses": Shown(("dev-org losses", "dev-org losses --json"), ("dev-org set-aside", "dev-org diagnose")),
    "merge": Shown(("dev-org merge --status", "dev-org merge --off"), ("dev-org approve", "dev-org status")),
    "message": Shown(
        ('dev-org message --task t-GH-77 --to worker --text "Is it ready?"',),
        ("dev-org thread", "dev-org send"),
    ),
    "model": Shown(("dev-org model",), ("dev-org node",)),
    "modules": Shown(("dev-org modules", "dev-org modules --json"), ("dev-org quality", "dev-org who")),
    "move": Shown(("dev-org move src/pkg/a.py helper src/pkg/b.py",), ("dev-org modules", "dev-org quality")),
    "needs": Shown(("dev-org needs", "dev-org needs --json"), ("dev-org status", "dev-org answer")),
    "node": Shown(("dev-org node",), ("dev-org places", "dev-org model")),
    "pause": Shown(('dev-org pause --reason "Moving the hub"',), ("dev-org resume", "dev-org stop")),
    "places": Shown(("dev-org places", "dev-org places --json"), ("dev-org node",)),
    "quality": Shown(("dev-org quality", "dev-org quality --hotspots"), ("dev-org modules", "dev-org check")),
    "ready-check": Shown(("dev-org ready-check 17",), ("dev-org issue-check", "dev-org next")),
    "reconstruct": Shown(("dev-org reconstruct",), ("dev-org backup", "dev-org log")),
    "restart": Shown(("dev-org restart", "dev-org restart --update"), ("dev-org update", "dev-org doctor")),
    "resume": Shown(("dev-org resume",), ("dev-org pause", "dev-org start")),
    "roles": Shown(("dev-org roles --role maintainer",), ("dev-org send", "dev-org sessions")),
    "sandbox": Shown(
        ('dev-org sandbox run --provider cathedral --command "make test"',),
        ("dev-org places", "dev-org check"),
    ),
    "scenario": Shown(
        (
            "dev-org scenario reset --repo owner/name --file scenario.toml",
            "dev-org scenario run --history",
        ),
        ("dev-org work",),
    ),
    "send": Shown(
        ('dev-org send --task t-GH-77 --to maintainer --text "Is it ready?"',),
        ("dev-org message", "dev-org roles"),
    ),
    "session": Shown(("dev-org session --task t-GH-77",), ("dev-org transcript",)),
    "sessions": Shown(
        ("dev-org sessions list --actor human-1", "dev-org sessions register --client voice"),
        ("dev-org login", "dev-org api"),
    ),
    "set-aside": Shown(
        ("dev-org set-aside", "dev-org set-aside --json"), ("dev-org needs", "dev-org losses")
    ),
    "spec-check": Shown(
        ("dev-org spec-check --file spec.md", "dev-org spec-check --touches R7"), ("dev-org coverage",)
    ),
    "stats": Shown(("dev-org stats", "dev-org stats --window 7d"), ("dev-org flow",)),
    "steer": Shown(('dev-org steer --task t-GH-77 --text "Keep the tests."',), ("dev-org say",)),
    "tests": Shown(("dev-org tests owners",), ("dev-org docs", "dev-org modules")),
    "thread": Shown(("dev-org thread --thread msg-1",), ("dev-org message",)),
    "tmux": Shown(("dev-org tmux", "dev-org tmux --apply"), ("dev-org attach", "dev-org top")),
    "top": Shown(("dev-org top",), ("dev-org status", "dev-org tmux")),
    "update": Shown(("dev-org update", "dev-org update --apply"), ("dev-org restart", "dev-org stop")),
    "upgrade": Shown(("dev-org upgrade",), ("dev-org deploy", "dev-org update")),
    "who": Shown(("dev-org who src/dev_org/cli.py", "dev-org who 17"), ("dev-org modules",)),
    "work": Shown(("dev-org work --dry-run", "dev-org work --loop"), ("dev-org next", "dev-org deliver")),
    "workload": Shown(("dev-org workload", "dev-org workload --json"), ("dev-org compare", "dev-org roles")),
}
