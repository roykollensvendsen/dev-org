"""Shell completion for the dev-org command line (t-GH-202).

The command names here and the table of options in ``dev_org.entries.cli.command_options`` are the one
source of truth for both the parser that ``--help`` reads and the completion scripts that
``dev-org completion`` prints, so the two can never drift.
``dev-org completion bash`` prints a bash ``complete`` function; ``dev-org completion zsh``
prints a zsh ``#compdef`` function. Each command line a newcomer types completes its
subcommand and then that subcommand's own options.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli.command_options import COMMAND_OPTIONS

if TYPE_CHECKING:
    from dev_org.entries.cli.command_options import Option

PROG = "dev-org"

#: Short descriptions shown for each command in ``dev-org --help`` and reused
#: as the *words* a completion offers. Order is the command list order.
COMMAND_HELP: dict[str, str] = {
    "answer": "answer a question that waits on you",
    "approve": "carry out an issue's newest split proposal, exactly once",
    "attach": "go to dev-org's tmux session, or to one delivery",
    "audit": "one always-on detect-and-repair pass over the board",
    "backup": "store the durable log's history and keep the newest seven dumps",
    "backlog": "show an old issue from the backup, or export and import every stored task",
    "check": "run the repository's fast checks (the same lines CI runs)",
    "commands": "list every command and its options, as JSON for an agent with --json",
    "compare": "compare actors by workload measures, with the data basis stated",
    "completion": "print a shell completion script for bash or zsh",
    "cooperate": "run a composed cooperation recipe and print its evidence",
    "coverage": "list each requirement of a specification with the epics that name it",
    "deliver": "run one live delivery: a real issue to a real pull request",
    "deploy": "set up or upgrade a hub on another machine over SSH, as a user service",
    "diagnose": "find why merges fell: the flow playbook over the trace and transcripts",
    "docs": "which module owns each specification heading and design note",
    "doctor": "is everything this program needs in place?",
    "follow": "stream the organisation's event log; look back with a filter",
    "flow": "show throughput from the durable log: how long CI checks take",
    "graph": "the backlog's dependency graph, one state per issue",
    "health": "one screen answers the tilsyn's agenda: sessions, next, holds, chain, last",
    "import": "read an exported dev-org.work.v2 task file into an empty dev-org",
    "init": "map the repo, CI, board, and resources; establish project links",
    "api": "serve the local API socket a session outside the hub reads and sends through",
    "inbox": "a session reads its own durable message inbox",
    "interrupt": "ask a running work --loop to stop gracefully at its next boundary",
    "issue": "edit an issue's body through dev-org, once the slice grammar passes it",
    "issue-check": "check an issue body against the slice grammar, or sweep every open issue",
    "issue-size": "which issue traits made deliveries end unfinished in the last 14 days",
    "keep": "start a lost loop again within 60 s; --once: look once, then exit",
    "iteration": "print one iteration's report from the board and the log",
    "knowledge": "share or query a durable knowledge item (experience memory)",
    "lessons": "list the written lessons by category, with counts",
    "losses": "what stopped work over the last 14 days, by cause",
    "log": "the log page: what happened, one event per line, at any width",
    "login": "give the voice client its token, or take it back",
    "lookup": "read an old issue or pull request from dev-org's own copy, without GitHub",
    "merge": "arm auto-merge for every PR that clears the gates, or switch it off",
    "message": "send a question, answer, or handover on a task's thread",
    "model": "show how a delivery's engine model is chosen",
    "next": "what would be picked next, and why",
    "node": "list the dispatch nodes a delivery can run on, and how",
    "reconstruct": "re-append events from the temporary trace into the durable log",
    "ready-check": "report whether one issue is ready for the loop to pick",
    "restart": "stop, then start the OpenCode services safely (--update between them)",
    "roles": "resolve a role address to its current live sessions",
    "sandbox": "run one job in a rented room and bring the result home",
    "say": "send your words into one issue's running delivery",
    "scenario": "reset a test project, or run its scenario and report expected and actual",
    "session": "drill into one delivery's engine session and print its transcript",
    "sessions": "register or revoke a client session for an actor",
    "send": "send a low-level message to a session or role",
    "set-aside": "the issues set aside, by cause, with what brings each back",
    "needs": "what waits on you, each item with the command that answers it",
    "modules": "the module graph: each module, the contracts it provides, each use",
    "move": "move a function or class to another module and rewrite its imports",
    "who": "whom to ask: the modules a path or an issue touches, with their experts and owner",
    "tests": "which module owns each test file in tests/: the module it imports most",
    "pause": "stop the loop for planned work, so the night watch starts none until resume",
    "resume": "lift a pause and start the loop again",
    "places": "where work runs: each place, lanes busy, spend against the cap",
    "epics-file": "show a new project's epics, and file them once on the board after --yes",
    "project": "check that every requirement of a project's specification belongs to an epic",
    "quality": "code quality per module, layer and system, graded A to E",
    "stats": "how development goes over time: merges per hour over a window",
    "top": "follow dev-org in a terminal view: overview, board, issue, session",
    "show": "one issue: state, attempts, pull request, checks, what it waits for",
    "spec-check": "check a specification's structure, or show what a requirement touches",
    "start": "start the loop; --once: one look at the board, then stop",
    "status": "what runs, what is next, what needs you",
    "steer": "send a prompt into a running delivery session to debug and steer",
    "stop": "stop the loop, or end one issue's running attempt now",
    "thread": "list an inspectable message thread by id",
    "tmux": "render the ongoing deliveries as a colour-coded tmux group",
    "transcript": "what the engine said and did",
    "update": "upgrade OpenCode while dev-org is stopped, then verify its version",
    "upgrade": "move the hub's own dev-org checkout to the newest main and sync it",
    "work": "pick the next clear issue from the board and deliver it",
    "workload": "show workload by role and by agent from the durable log",
}


def _commands() -> list[tuple[str, str]]:
    """Every command as (name, short help), in declaration order."""
    return list(COMMAND_HELP.items())


def _option_strings(options: tuple[Option, ...]) -> tuple[str, ...]:
    """The flags a command offers, with the always-present --help, sorted and de-duplicated."""
    seen: set[str] = set()
    result: list[str] = []
    for option in options:
        for flag in option.flags:
            if flag not in seen:
                seen.add(flag)
                result.append(flag)
    result.extend(extra for extra in ("--help", "-h") if extra not in seen)
    return tuple(sorted(result))


def _zsh_safe(text: str) -> str:
    """A help line safe to embed in a zsh single-quoted entry."""
    return text.replace("'", "").replace(":", " ").strip()


def bash_script() -> str:
    """A bash completion function: subcommands, then each command's options."""
    commands = _commands()
    command_names = " ".join(name for name, _ in commands)
    lines: list[str] = [
        f"# bash completion for {PROG} (generated from the command's own table)",
        f"_{PROG}() {{",
        "    local cur sub i",
        '    cur="${COMP_WORDS[COMP_CWORD]}"',
        '    sub=""',
        "    for ((i=1; i<COMP_CWORD; i++)); do",
        '        case "${COMP_WORDS[i]}" in',
        "            -*) ;;",
        '            *) sub="${COMP_WORDS[i]}"; break ;;',
        "        esac",
        "    done",
        '    local opts=""',
        '    case "$sub" in',
    ]
    for name, _ in commands:
        opts = " ".join(_option_strings(COMMAND_OPTIONS[name]))
        lines.append(f'        {name}) opts="{opts}" ;;')
    lines.append(f'        *) opts="{command_names} --help -h" ;;')
    lines.append("    esac")
    lines.append('    COMPREPLY=( $(compgen -W "$opts" -- "$cur") )')
    lines.append("    return 0")
    lines.append("}")
    lines.append(f"complete -F _{PROG} {PROG}")
    return "\n".join(lines) + "\n"


def zsh_script() -> str:
    """A zsh ``#compdef`` function: subcommands, then each command's options."""
    commands = _commands()
    command_entries = " ".join(f"'{name}:{_zsh_safe(help_text)}'" for name, help_text in commands)
    lines: list[str] = [
        f"#compdef {PROG}",
        f"_{PROG}() {{",
        "    local -a commands opts",
        f"    commands=( {command_entries} )",
        "    if (( CURRENT == 2 )); then",
        "        _describe 'command' commands",
        "    else",
        '        local sub="$words[2]"',
        "        opts=()",
        '        case "$sub" in',
    ]
    for name, _ in commands:
        opts = " ".join(f"'{flag}'" for flag in _option_strings(COMMAND_OPTIONS[name]))
        lines.append(f"            {name}) opts=( {opts} ) ;;")
    lines.append(f"            *) opts=( {command_entries} ) ;;")
    lines.append("        esac")
    lines.append('        (( ${#opts[@]} )) && compadd -- "${opts[@]}"')
    lines.append("    fi")
    lines.append("}")
    lines.append(f'_{PROG} "$@"')
    return "\n".join(lines) + "\n"


def script(shell: str) -> str:
    """The completion script for ``bash`` or ``zsh``; bash for anything else."""
    return zsh_script() if shell == "zsh" else bash_script()
