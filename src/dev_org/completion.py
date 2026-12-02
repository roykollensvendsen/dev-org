"""Shell completion for the dev-org command line (t-GH-202).

A single table here is the one source of truth for both the parser that
``--help`` reads and the completion scripts that ``dev-org completion``
prints, so the two can never drift: the table is what the parser is built
from and what the generated script names. ``dev-org completion bash`` prints a
bash ``complete`` function; ``dev-org completion zsh`` prints a zsh
``#compdef`` function. Each command line a newcomer types completes its
subcommand and then that subcommand's own options.
"""

from __future__ import annotations

from dataclasses import dataclass

PROG = "dev-org"


@dataclass(frozen=True)
class Option:
    """One command-line option: its flags, help, and how the parser adds it.

    ``kind`` is ``"str"`` for a value, ``"flag"`` for a switch, or ``"float"``
    for a numeric value; ``action`` is only ever ``"store_true"`` (a switch).
    ``dest`` overrides argparse's default destination where the handler reads a
    friendlier name than the flag implies.
    """

    flags: tuple[str, ...]
    help: str
    action: str | None = None
    default: object | None = None
    dest: str | None = None
    kind: str = "str"


#: Short descriptions shown for each command in ``dev-org --help`` and reused
#: as the *words* a completion offers. Order is the command list order.
COMMAND_HELP: dict[str, str] = {
    "check": "run the repository's fast checks (the same lines CI runs)",
    "compare": "compare actors by workload measures, with the data basis stated",
    "completion": "print a shell completion script for bash or zsh",
    "deliver": "run one live delivery: a real issue to a real pull request",
    "follow": "stream the organisation's event log; look back with a filter",
    "init": "map the repo, CI, board, and resources; establish project links",
    "message": "send a question, answer, or handover on a task's thread",
    "model": "show how a delivery's engine model is chosen",
    "node": "list the dispatch nodes a delivery can run on, and how",
    "reconstruct": "re-append events from the temporary trace into the durable log",
    "session": "drill into one delivery's engine session and print its transcript",
    "sessions": "register or revoke a client session for an actor",
    "steer": "send a prompt into a running delivery session to debug and steer",
    "tmux": "render the ongoing deliveries as a colour-coded tmux group",
    "work": "pick the next clear issue from the board and deliver it",
    "workload": "show workload by role and by agent from the durable log",
}

#: The default GitHub repository deliveries run against.
_REPO_DEFAULT = "roykollensvendsen/dev-org"

_REPO = Option(("--repo",), "the GitHub repository to read or deliver on", default=_REPO_DEFAULT)
_WORKSPACE = Option(("--workspace",), "the working copy the engine should use")
_DRY_RUN = Option(("--dry-run",), "show what would be done without writing it", action="store_true")
_NODE = Option(
    ("--node",),
    "deliver/work: run the engine session on this dispatch node (local|targon|hippius) (#201)",
)
_MODEL = Option(
    ("--model",),
    "deliver/work: run this delivery's engine session with this model instead of the config default (#208)",
)
_TASK = Option(("--task",), "the task id (e.g. t-GH-77) this command works on", dest="task_id")
_ATTEMPT = Option(
    ("--attempt",),
    "the attempt id (a run identity); default: the newest for the task",
    dest="attempt_id",
)
_TEXT = Option(("--text",), "the text to send")

#: The identity-scope options the operator surfaces (session, steer) share.
_IDENTITY: tuple[Option, ...] = (
    Option(("--actor",), "the operator's actor id", dest="actor_id"),
    Option(("--project",), "the operator's project id", dest="project_id"),
    Option(("--org",), "the operator's organization id", dest="organization_id"),
    Option(("--role",), "the operator's role", dest="role"),
)

#: Every option each command accepts, keyed by command name. ``-h/--help`` is
#: added by argparse itself and is always in the completion lists too.
COMMAND_OPTIONS: dict[str, tuple[Option, ...]] = {
    "check": (),
    "compare": (
        Option(
            ("--hide",),
            "comma-separated measures to hide (volume,priority,wait,complexity,quality)",
        ),
    ),
    "completion": (),
    "deliver": (
        _REPO,
        Option(("--issue",), "the issue number to deliver"),
        _NODE,
        _MODEL,
        _WORKSPACE,
        _DRY_RUN,
    ),
    "follow": (
        _TASK,
        Option(("--since",), "look back starting at this ISO time (e.g. 2026-12-01T09:00:00)"),
        Option(("--until",), "look back up to this ISO time"),
    ),
    "init": (),
    "model": (
        Option(
            ("--node",),
            "the dispatch node whose model rule to show (local|targon|hippius)",
            dest="node",
        ),
    ),
    "message": (
        _TASK,
        Option(("--from",), "the sender's role", dest="from_role"),
        Option(("--to",), "the recipient's role", dest="to_role"),
        Option(("--text",), "the message text", dest="text"),
        Option(("--kind",), "question, answer, or handover (default question)"),
        Option(("--reply-to",), "the question's message id to answer", dest="reply_to"),
    ),
    "node": (Option(("--node",), "the dispatch node to inspect (local|targon|hippius)"),),
    "reconstruct": (),
    "session": (_TASK, _ATTEMPT, *_IDENTITY),
    "sessions": (
        Option(("--sessions-action",), "register, revoke, or list", dest="sessions_action"),
        Option(("--actor",), "the actor the session belongs to", dest="actor_id"),
        Option(("--client",), "dashboard, mcp, or voice", dest="client_type"),
        Option(("--session",), "the session id to revoke", dest="session_id"),
    ),
    "steer": (_TASK, _ATTEMPT, _TEXT, *_IDENTITY),
    "tmux": (Option(("--apply",), "create or update real devorg- tmux sessions", action="store_true"),),
    "work": (
        _REPO,
        _NODE,
        _MODEL,
        _WORKSPACE,
        _DRY_RUN,
        Option(("--loop",), "keep choosing and delivering one issue per cycle", action="store_true"),
        Option(
            ("--interval",),
            "seconds between loop cycles (default 60; 0 allowed for tests and scheduled runs)",
            default=60,
            kind="float",
        ),
        Option(
            ("--max-cycles",),
            "stop the loop after this many cycles (default: run until interrupted)",
        ),
    ),
    "workload": (),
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
