"""Every option each dev-org command accepts, in one table (ADR-DEV-018).

The parser that ``--help`` reads is built from this table, and the shell
completion scripts name the same options, so the two can never drift.
"""

from __future__ import annotations

from dataclasses import dataclass

from dev_org.foundation.support import hub_repo


@dataclass(frozen=True)
class Option:
    """One command-line option: its flags, help, and how the parser adds it.

    ``kind`` is ``"str"`` for a value, ``"optional"`` for one that may be left
    out, or ``"float"``; ``action`` is ``"store_true"`` (a switch) or
    ``"append"`` (a value that may be given more than once).
    ``dest`` overrides argparse's default destination where the handler reads a
    friendlier name than the flag implies.
    """

    flags: tuple[str, ...]
    help: str
    action: str | None = None
    default: object | None = None
    dest: str | None = None
    kind: str = "str"


#: The default GitHub repository deliveries run against: the hub's own project
#: from the settings, read when the parser is built (t-GH-912).
_REPO_DEFAULT = hub_repo.hub_repository

_REPO = Option(
    ("--repo",),
    "the GitHub repository to read or deliver on, or local:<dir> for the file-based board",
    default=_REPO_DEFAULT,
)
_WORKSPACE = Option(("--workspace",), "the working copy the engine should use")
_DRY_RUN = Option(("--dry-run",), "show what would be done without writing it", action="store_true")
_NODE = Option(
    ("--node",),
    "deliver/work: run the engine session on this dispatch node (local|targon|hippius)",
)
_MODEL = Option(
    ("--model",),
    "deliver/work: run this delivery with this model instead of the settings model (DEL-R41)",
)
_ENGINE = Option(
    ("--engine",),
    "deliver/work: run this delivery with this engine (opencode|claude-code)",
)
_PLACE = Option(
    ("--place",),
    "run this delivery's engine on this rented place (local|trajrl); a paid place needs its daily cap",
)
_TASK = Option(("--task",), "the task id this command works on: t-GH- and the issue number", dest="task_id")
_ATTEMPT = Option(
    ("--attempt",),
    "the attempt id (a run identity); default: the newest for the task",
    dest="attempt_id",
)
_TEXT = Option(("--text",), "the text to send")
_NARROW = Option(
    ("--narrow",),
    "show the 40-column form even when the terminal is wider",
    action="store_true",
)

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
    "answer": (
        _REPO,
        _DRY_RUN,
        Option(("--json",), "print the result as one dev-org.result.v1 object", action="store_true"),
    ),
    "approve": (_REPO, _DRY_RUN),
    "attach": (),
    "audit": (
        _REPO,
        Option(
            ("--repair",),
            "repair the mechanically fixable findings and journal each as an event",
            action="store_true",
        ),
        Option(
            ("--json",),
            "print the audit report as JSON, machine-readable",
            action="store_true",
        ),
    ),
    "backup": (
        Option(
            ("--check",),
            "restore the newest dump into a database of its own and prove it restores",
            action="store_true",
        ),
    ),
    "backlog": (
        Option(("--json",), "print the entry as one document, as the backup stores it", action="store_true"),
        Option(("--title",), "edit: the task's new title"),
        Option(("--body-file",), "edit: a file holding the task's new text", dest="body_file"),
        Option(("--priority",), "edit: the task's new priority, P0, P1 or P2"),
        Option(("--add-label",), "edit: a label to add; may be given more than once", action="append"),
        Option(("--remove-label",), "edit: a label to remove; may be given more than once", action="append"),
        Option(("--by",), "edit: who makes the change (default: this user)"),
        Option(
            ("--file",),
            "import: the export file to read into an empty store; without it, copy every GitHub issue",
        ),
    ),
    "check": (
        Option(("--reverse",), "run the whole suite once in reverse order", action="store_true"),
        Option(("--shuffle",), "run the whole suite shuffled; a seed replays that order", kind="optional"),
    ),
    "commands": (Option(("--json",), "print one dev-org.commands.v1 document", action="store_true"),),
    "compare": (
        Option(
            ("--hide",),
            "comma-separated measures to hide (volume,priority,wait,complexity,quality)",
        ),
        Option(
            ("--json",),
            "print the report as one dev-org.compare.v1 object",
            action="store_true",
        ),
    ),
    "completion": (),
    "cooperate": (
        _TASK,
        Option(("--asker-role",), "the role that asks (default worker)", dest="asker_role"),
        Option(("--asker-session",), "the asking session id", dest="asker_session"),
        Option(("--answerer-role",), "the role that answers (default maintainer)", dest="answerer_role"),
        Option(("--answerer-session",), "the answering session id", dest="answerer_session"),
        Option(("--question",), "the question role A asks"),
        Option(("--answer",), "the answer role B gives"),
        Option(("--knowledge-problem",), "the lesson's problem, shared after", dest="knowledge_problem"),
        Option(("--knowledge-approach",), "the lesson's approach, shared after", dest="knowledge_approach"),
        Option(("--node-a",), "the asking session's node (default node-local)", dest="node_a"),
        Option(("--node-b",), "the answering session's node (default node-local)", dest="node_b"),
    ),
    "coverage": (
        Option(
            ("--spec",),
            "the project's specification: a folder of markdown pages, or a file",
        ),
        Option(
            ("--epic",),
            "an epic file to check against; give it again for more (default: the board's open epics)",
            action="append",
            dest="epics",
        ),
        _REPO,
        Option(
            ("--json",),
            "print the coverage as one dev-org.requirement-coverage.v1 object",
            action="store_true",
        ),
    ),
    "deploy": (
        _REPO,
        Option(("--key",), "the GitHub App key to copy (default: the one in this machine's config folder)"),
        Option(("--app-id",), "the GitHub App's id (default: GITHUB_APP_ID)", dest="app_id"),
        Option(("--source",), "where the host clones dev-org from (default: dev-org's GitHub repository)"),
    ),
    "deliver": (
        _REPO,
        Option(("--issue",), "the issue number to deliver"),
        _NODE,
        _MODEL,
        _ENGINE,
        _PLACE,
        _WORKSPACE,
        _DRY_RUN,
        Option(
            ("--wait",),
            "after starting, follow the issue's log until the attempt ends",
            action="store_true",
        ),
    ),
    "doctor": (),
    "follow": (
        _TASK,
        Option(("--since",), "look back starting at this ISO time (e.g. 2026-12-01T09:00:00)"),
        Option(
            ("--until",),
            "look back up to this ISO time; or, with an issue, wait until it is in "
            "this state (merged, closed, done, failed, ...): exit 0 there, 1 if it ends elsewhere",
        ),
        Option(
            ("--json",),
            "print the events as dev-org.event.v1 records, one per line",
            action="store_true",
        ),
        Option(
            ("--watch",),
            "keep refreshing on this interval (seconds); 0 runs once",
            default=None,
            kind="float",
        ),
        Option(
            ("--cursor",),
            "the reader id whose cursor to continue from (default: the process)",
            default=None,
        ),
    ),
    "flow": (
        Option(
            ("--json",),
            "print the report as one dev-org.flow.v1 object",
            action="store_true",
        ),
        Option(("--since",), "start the report at this time (default: today from midnight)"),
        Option(
            ("--stages",),
            "print one row per stage of CLI-R50: median stay, now, and oldest",
            action="store_true",
        ),
        Option(
            ("--hourly",),
            "print one row per hour (default: the last 24 h): merged, ready, draft, other, with a bar",
            action="store_true",
        ),
        Option(
            ("--pace",),
            "print one row per hour (default: the last 24 h): issues started, PRs merged and waiting,"
            " median lead time, load, and the work in progress they imply beside the lanes running",
            action="store_true",
        ),
        Option(("--bucket",), "the width of one --hourly row: 1h (default) or 30m"),
        Option(
            ("--mark",),
            "draw a labelled line on the --hourly chart at <time>=<label>; a bare time is local"
            " time, the zone the rows are shown in, and one ending in Z or +HH:MM is read as given;"
            " repeatable",
            action="append",
        ),
    ),
    "graph": (
        Option(("--json",), "print the graph as one dev-org.view.v1 document", action="store_true"),
        Option(
            ("--detail",), "print the detail card of one issue: why it waits, who holds it, its pull request"
        ),
    ),
    "health": (),
    "import": (),
    "init": (
        Option(("--hub",), "the folder to set one project hub up in (the hub's own two dev-org folders)"),
        Option(
            ("--project",),
            "the one project the hub serves, as owner/name; stored in the [project] repository setting",
        ),
        Option(
            ("--engine",),
            "the engine the hub's deliveries run with by default (stored in [project])",
        ),
        Option(
            ("--model",),
            "the model the hub's deliveries run with by default (stored in [project])",
        ),
        Option(
            ("--write",),
            "write a missing issue form and CI workflow from dev-org's templates; keep existing files",
            action="store_true",
        ),
    ),
    "model": (
        Option(
            ("--node",),
            "the dispatch node whose model rule to show (local|targon|hippius)",
            dest="node",
        ),
    ),
    "api": (Option(("--socket",), "the Unix socket to listen on (default in the state folder)"),),
    "inbox": (
        Option(
            ("--session",),
            "the session id whose inbox to read; without it, the issues from outside",
            dest="session_id",
        ),
        Option(
            ("--json",), "print the issues from outside as one dev-org.inbox.v1 document", action="store_true"
        ),
    ),
    "merge": (
        _REPO,
        Option(("--state",), "the durable state file (~/.config/dev-org/merge-state.json)"),
        Option(("--off",), "switch automatic merging off and disarm live auto-merges", action="store_true"),
        Option(("--on",), "switch automatic merging on", action="store_true"),
        Option(("--shadow",), "start a fresh shadow period of N rounds (0 arms immediately)"),
        Option(("--status",), "print the durable merge state without changing it", action="store_true"),
    ),
    "lessons": (),
    "losses": (Option(("--json",), "print the sum flow.losses records, as JSON", action="store_true"),),
    "knowledge": (
        Option(("--scope",), "record scope: organization, role, project, component, or worker"),
        Option(("--problem",), "the problem or context the record answers"),
        Option(("--approach",), "the recommended approach or pitfall"),
        _TASK,
        Option(("--responsible",), "who curates the record (default worker)"),
        Option(("--role-id",), "role scope: the role guild id", dest="role_id"),
        Option(("--project-id",), "project/component scope: the project id", dest="project_id"),
        Option(("--component",), "component scope: the component name"),
        Option(("--worker-id",), "worker scope: the worker id", dest="worker_id"),
        Option(("--role",), "query: the worker's role (default worker)"),
        Option(
            ("--authorized",),
            "query: comma-separated projects the worker is authorized for",
            dest="authorized_projects",
        ),
    ),
    "log": (
        _NARROW,
        Option(
            ("--since",),
            "show events from this time on: 09:15, 2026-12-01, 2026-12-01T09:15, 2h or today",
        ),
        Option(("--until",), "show events up to this time, its own moment left out"),
        Option(("--follow",), "keep reading the log until Ctrl-C", action="store_true"),
        Option(
            ("--json",),
            "print the events as dev-org.event.v1 records, one per line",
            action="store_true",
        ),
    ),
    "interrupt": (),
    "keep": (Option(("--once",), "look once: start the loop if it is lost, then exit", action="store_true"),),
    "iteration": (Option(("--repo",), "the repository whose milestone to read", default=_REPO_DEFAULT),),
    "issue-size": (_REPO, Option(("--json",), "print the measure as JSON", action="store_true")),
    "issue": (
        _REPO,
        Option(("--body-file",), "a file holding the issue's body", dest="body_file"),
        Option(("--title",), "create: the new issue's title"),
    ),
    "issue-check": (
        _REPO,
        Option(
            ("--file",),
            "check the body kept in this file against the slice grammar",
            dest="path",
        ),
        Option(
            ("--all",),
            "scan every open issue and list the grammar-broken ones",
            dest="scan_all",
            action="store_true",
        ),
        Option(
            ("--json",),
            "print the grammar report as JSON and exit non-zero when not valid",
            action="store_true",
        ),
    ),
    "login": (
        Option(("--revoke",), "take the voice client's token back", action="store_true"),
        Option(("--days",), "how many whole days the token works (default: until it is taken back)"),
    ),
    "lookup": (
        Option(("--json",), "print the task as one document, as the copy stores it", action="store_true"),
    ),
    "message": (
        _TASK,
        Option(("--from",), "the sender's role", dest="from_role"),
        Option(("--to",), "the recipient's role", dest="to_role"),
        Option(("--text",), "the message text", dest="text"),
        Option(("--kind",), "question, answer, or handover (default question)"),
        Option(("--reply-to",), "the question's message id to answer", dest="reply_to"),
    ),
    "next": (_REPO,),
    "node": (Option(("--node",), "the dispatch node to inspect (local|targon|hippius)"),),
    "reconstruct": (
        Option(
            ("--from-copy",),
            "write the hub's log back from its [log] copy folder",
            action="store_true",
            dest="from_copy",
        ),
    ),
    "ready-check": (
        Option(
            ("--issue",),
            "the issue number to check readiness for",
            dest="issue",
        ),
        Option(
            ("--json",),
            "print the readiness report as JSON and exit non-zero when not ready",
            action="store_true",
        ),
    ),
    "restart": (
        Option(
            ("--update",),
            "run an update in the stopped window, between stop and start",
            action="store_true",
        ),
        Option(
            ("--timeout",),
            "seconds to wait for live deliveries to drain before giving up (default 7200)",
            dest="timeout",
            kind="float",
        ),
    ),
    "roles": (Option(("--role",), "the role address to resolve to its live sessions"),),
    "sandbox": (
        Option(("--provider",), "the rented-room provider to run on (none can run a job yet)"),
        Option(("--commit",), "the commit to run the job at (default HEAD)"),
        Option(
            ("--command",),
            "the one command the room runs (default: the test suite with a JUnit report)",
            dest="job_command",
        ),
        Option(("--result",), "comma-separated result files to bring home (default dev-org-results.xml)"),
        Option(("--out",), "where the untrusted results go (default: a new directory outside the tree)"),
        Option(("--lifetime",), "seconds after which the provider ends the room (default 2400)"),
        Option(("--timeout",), "seconds the command may run (default 1800)"),
    ),
    "say": (_DRY_RUN,),
    "scenario": (
        Option(("--repo",), "the test project to reset, as owner/name (required)", dest="scenario_repo"),
        Option(("--file",), "the scenario file whose issues are filed again (required)"),
        Option(("--limit",), "run: seconds before an open case times out (default 1800)", kind="float"),
        Option(("--json",), "run: print the report as one JSON object", action="store_true"),
        Option(("--history",), "run: print the kept runs, oldest first", action="store_true"),
        Option(
            ("--compare",), "run: start nothing, print what the newest kept run changed", action="store_true"
        ),
    ),
    "session": (_TASK, _ATTEMPT, *_IDENTITY),
    "sessions": (
        Option(
            ("--sessions-action",),
            "old spelling of the verb word, for one generation: register, revoke, or list",
            dest="sessions_action",
        ),
        Option(("--actor",), "the actor the session belongs to", dest="actor_id"),
        Option(("--client",), "dashboard, mcp, or voice", dest="client_type"),
        Option(("--session",), "the session id to revoke", dest="session_id"),
    ),
    "status": (
        _REPO,
        Option(
            ("--watch",),
            "keep refreshing the overview in place on this command's cadence (the devorg tmux window 0)",
            action="store_true",
            dest="watch",
        ),
        Option(("--json",), "print the overview as one dev-org.view.v1 document", action="store_true"),
    ),
    "diagnose": (
        Option(("--since",), "start the window at this time (default: 2h before now)"),
        Option(("--budget",), "the engine's seconds for one attempt (default 1320)"),
        Option(("--json",), "print the findings as one dev-org.view.v1 document", action="store_true"),
    ),
    "needs": (
        Option(("--json",), "print what needs you as one dev-org.view.v1 document", action="store_true"),
    ),
    "modules": (Option(("--json",), "print the module graph as one JSON document", action="store_true"),),
    "docs": (Option(("--json",), "print the owners as one JSON document", action="store_true"),),
    "move": (),
    "who": (
        _REPO,
        Option(("--json",), "print the modules as one dev-org.who.v1 document", action="store_true"),
    ),
    "tests": (
        Option(("--json",), "print the owners as one dev-org.test-owners.v1 document", action="store_true"),
    ),
    "places": (Option(("--json",), "print the places as one dev-org.view.v1 document", action="store_true"),),
    "epics-file": (
        Option(("--yes",), "file the epics; without it the command only shows them", action="store_true"),
        Option(
            ("--json",),
            "print the filed and skipped epics as one dev-org.epics-file.v1 document",
            action="store_true",
        ),
        Option(("--spec",), "the project's specification; refuse an epic naming a requirement it lacks"),
        _REPO,
        Option(
            ("--dry-run",),
            "show the first look over a file of epic drafts in waiting order, filing nothing",
            action="store_true",
        ),
    ),
    "project": (
        Option(("--spec",), "the project's specification, whose requirement ids the epics must name"),
        _REPO,
    ),
    "quality": (
        Option(("--json",), "print the measures as one dev-org.quality.v1 document", action="store_true"),
        Option(("--hotspots",), "print the Hotspots ranking, worst first", action="store_true"),
        Option(("--sublevels",), "print the sub-levels inside this layer, from the bottom up"),
        Option(("--edges",), "print this many import edges whose removal alone lowers coupling most"),
        Option(("--try-cut",), "print the propagation cost before and after the import A:B is gone"),
        Option(
            ("--add",),
            "with --try-cut: an import C:D the change adds, repeatable; C or D may be a new module",
            action="append",
        ),
        Option(("--try-join",), "print the new cycles that joining the modules A:B would make"),
        Option(("--record",), "append this commit's record to the history, once", action="store_true"),
        Option(("--history",), "print the quality history as JSON", action="store_true"),
        Option(("--module",), "with --history: one line per kept record for this module"),
        Option(("--backfill",), "rebuild the history from past days on main", action="store_true"),
        Option(("--days",), "with --backfill: how many past days to rebuild"),
    ),
    "stats": (
        Option(("--window",), "the window: 24h, 48h or 7d (default 24h)"),
        Option(("--json",), "print the series as one dev-org.view.v1 stats document", action="store_true"),
    ),
    "top": (),
    "show": (
        _NARROW,
        _REPO,
        Option(
            ("--json",),
            "print the issue as one dev-org.issue.v1 object",
            action="store_true",
        ),
    ),
    "set-aside": (_REPO, Option(("--json",), "print the same report as JSON", action="store_true")),
    "send": (
        _TASK,
        Option(("--from",), "the sender's role (default worker)", dest="from_role"),
        Option(("--to",), "a recipient role or session id", dest="to_address"),
        Option(("--text",), "the message text", dest="text"),
        Option(("--kind",), "question or answer (default question)"),
        Option(("--reply-to",), "the question's message id to answer", dest="reply_to"),
        Option(("--sender-node",), "the dispatch node the sending session runs on", dest="sender_node"),
        Option(("--recipient-node",), "the dispatch node the recipient runs on", dest="recipient_node"),
    ),
    "spec-check": (
        Option(
            ("--file",),
            "a specification file to check for holes in its structure",
            dest="spec",
        ),
        Option(
            ("--touches",),
            "a requirement id to look up; give it again for more than one",
            action="append",
            dest="touches",
        ),
        Option(
            ("--epic",),
            "an epic file to search with --file and --touches; give it again for more",
            action="append",
            dest="epics",
        ),
        Option(("--json",), "print the reach or the holes as one document", action="store_true"),
    ),
    "start": (
        Option(("--once",), "look at the board once, play what is due, and stop", action="store_true"),
        Option(("--force",), "start the loop even on a hub the checks refuse", action="store_true"),
        _REPO,
        _NODE,
        _MODEL,
        _WORKSPACE,
        _DRY_RUN,
    ),
    "steer": (_TASK, _ATTEMPT, _TEXT, *_IDENTITY),
    "stop": (_DRY_RUN,),
    "pause": (Option(("--reason",), "why the loop is paused, shown in the watch's log and in status"),),
    "resume": (Option(("--force",), "start the loop even on a hub the checks refuse", action="store_true"),),
    "thread": (Option(("--thread",), "the thread id (a question's message id)", dest="thread_id"),),
    "tmux": (Option(("--apply",), "create or update real devorg- tmux sessions", action="store_true"),),
    "transcript": (
        _NARROW,
        Option(
            ("--all",),
            "print every entry of the attempt, with the engine's private reasoning",
            action="store_true",
        ),
        Option(
            ("--attempt",),
            "the attempt number to read; default: the newest",
            dest="attempt_number",
        ),
    ),
    "update": (
        Option(
            ("--version",),
            "the OpenCode version to upgrade to or roll back to (default: latest)",
            dest="version",
        ),
        Option(
            ("--apply",),
            "actually run opencode upgrade; without it, only report what it would do",
            action="store_true",
        ),
    ),
    "upgrade": (Option(("--checkout",), "the checkout to upgrade (default: the one this runs from)"),),
    "work": (
        _REPO,
        _NODE,
        _MODEL,
        _ENGINE,
        _WORKSPACE,
        _DRY_RUN,
        Option(("--loop",), "keep choosing and delivering one issue per cycle", action="store_true"),
        Option(
            ("--interval",),
            "seconds between loop cycles (default from the settings; 0 allowed for tests and scheduled runs)",
            default=None,
            kind="float",
        ),
        Option(
            ("--max-cycles",),
            "stop the loop after this many cycles (default: run until interrupted)",
        ),
        Option(
            ("--upgrade-every",),
            "with --loop: bring the hub code up to date this often while idle, such as 1h",
            default=None,
        ),
        Option(
            ("--max-concurrent",),
            "how many deliveries the loop may run at once (DEL-R15: default from the settings)",
            default=None,
        ),
    ),
    "workload": (
        Option(("--json",), "print the report as one dev-org.workload.v1 object", action="store_true"),
    ),
}
