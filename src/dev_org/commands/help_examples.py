"""The examples and see-also lines of the commands whose help has no written block.

Every ``--help`` shows examples and the commands to see also (CLI-R29). The
commands written out in full in :mod:`dev_org.commands.help` carry their own;
the rest take their purpose and sentences from the parser and their two
closing parts from here. Each example can be typed as it stands: it names no
issue and no code name, and the parser takes it.
"""

from __future__ import annotations

#: For each command, the examples it shows and the commands it names to see also.
EXAMPLES_AND_SEE_ALSO: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "audit": (("dev-org audit", "dev-org audit --json"), ("dev-org needs", "dev-org set-aside")),
    "backup": (("dev-org backup", "dev-org backup --check"), ("dev-org reconstruct",)),
    "backlog": (("dev-org backlog show 17", "dev-org backlog diff 17"), ("dev-org lookup", "dev-org issue")),
    "check": (("dev-org check",), ("dev-org quality", "dev-org doctor")),
    "commands": (("dev-org commands", "dev-org commands --json"), ("dev-org completion",)),
    "compare": (("dev-org compare", "dev-org compare --json"), ("dev-org workload",)),
    "completion": (("dev-org completion bash", "dev-org completion zsh"), ("dev-org commands",)),
    "cooperate": (("dev-org cooperate",), ("dev-org message", "dev-org knowledge")),
    "deploy": (("dev-org deploy hub.example.org",), ("dev-org upgrade", "dev-org doctor")),
    "diagnose": (
        ("dev-org diagnose flow", "dev-org diagnose flow --json"),
        ("dev-org flow", "dev-org losses"),
    ),
    "docs": (("dev-org docs owners", "dev-org docs owners --json"), ("dev-org tests", "dev-org modules")),
    "follow": (("dev-org follow", "dev-org follow 13"), ("dev-org log",)),
    "flow": (("dev-org flow", "dev-org flow --stages"), ("dev-org stats", "dev-org diagnose")),
    "import": (("dev-org import tasks.json",), ("dev-org backup",)),
    "api": (("dev-org api serve",), ("dev-org sessions",)),
    "inbox": (("dev-org inbox", "dev-org inbox accept 17"), ("dev-org message", "dev-org issue")),
    "interrupt": (("dev-org interrupt",), ("dev-org stop", "dev-org work")),
    "issue": (
        (
            "dev-org issue edit 17 --body-file body.md",
            'dev-org issue create --title "Fix" --body-file body.md',
        ),
        ("dev-org issue-check",),
    ),
    "knowledge": (
        ("dev-org knowledge query", "dev-org knowledge query --scope project"),
        ("dev-org lessons",),
    ),
    "lessons": (("dev-org lessons",), ("dev-org knowledge", "dev-org losses")),
    "losses": (("dev-org losses", "dev-org losses --json"), ("dev-org set-aside", "dev-org diagnose")),
    "lookup": (
        ("dev-org lookup issue 17", "dev-org lookup pr 18 --json"),
        ("dev-org backlog", "dev-org show"),
    ),
    "merge": (("dev-org merge --status", "dev-org merge --off"), ("dev-org approve", "dev-org status")),
    "message": (('dev-org message --to reviewer --text "Is it ready?"',), ("dev-org thread", "dev-org send")),
    "model": (("dev-org model",), ("dev-org node",)),
    "modules": (("dev-org modules", "dev-org modules --json"), ("dev-org quality", "dev-org who")),
    "move": (("dev-org move src/a.py helper src/b.py",), ("dev-org modules", "dev-org quality")),
    "who": (("dev-org who src/dev_org/cli.py", "dev-org who 17"), ("dev-org modules",)),
    "tests": (("dev-org tests owners", "dev-org tests owners --json"), ("dev-org docs", "dev-org modules")),
    "needs": (("dev-org needs", "dev-org needs --json"), ("dev-org status", "dev-org answer")),
    "node": (("dev-org node",), ("dev-org places", "dev-org model")),
    "places": (("dev-org places", "dev-org places --json"), ("dev-org node",)),
    "epics-file": (
        ("dev-org epics-file epics.md", "dev-org epics-file epics.md --yes"),
        ("dev-org coverage",),
    ),
    "quality": (("dev-org quality", "dev-org quality --hotspots"), ("dev-org modules", "dev-org check")),
    "stats": (("dev-org stats", "dev-org stats --window 7d"), ("dev-org flow",)),
    "reconstruct": (("dev-org reconstruct",), ("dev-org backup", "dev-org log")),
    "ready-check": (("dev-org ready-check 17", "dev-org ready-check 17 --json"), ("dev-org issue-check",)),
    "restart": (("dev-org restart", "dev-org restart --update"), ("dev-org update", "dev-org doctor")),
    "roles": (("dev-org roles", "dev-org roles --role reviewer"), ("dev-org send",)),
    "sandbox": (('dev-org sandbox run --command "make test"',), ("dev-org node",)),
    "scenario": (("dev-org scenario reset", "dev-org scenario run --json"), ("dev-org check",)),
    "session": (("dev-org session --task t-GH-77",), ("dev-org transcript",)),
    "sessions": (("dev-org sessions list", "dev-org sessions revoke"), ("dev-org login", "dev-org api")),
    "send": (('dev-org send --to reviewer --text "Is it ready?"',), ("dev-org message", "dev-org roles")),
    "set-aside": (("dev-org set-aside", "dev-org set-aside --json"), ("dev-org needs", "dev-org losses")),
    "spec-check": (("dev-org spec-check --file spec.md", "dev-org spec-check --json"), ("dev-org coverage",)),
    "steer": (('dev-org steer --task t-GH-77 --text "Keep the tests."',), ("dev-org say",)),
    "top": (("dev-org top",), ("dev-org status", "dev-org tmux")),
    "thread": (("dev-org thread",), ("dev-org message",)),
    "tmux": (("dev-org tmux", "dev-org tmux --apply"), ("dev-org attach", "dev-org top")),
    "update": (("dev-org update", "dev-org update --apply"), ("dev-org restart", "dev-org stop")),
    "upgrade": (("dev-org upgrade",), ("dev-org deploy", "dev-org update")),
    "work": (("dev-org work --dry-run", "dev-org work --loop"), ("dev-org next", "dev-org deliver")),
    "workload": (("dev-org workload", "dev-org workload --json"), ("dev-org compare", "dev-org roles")),
}
