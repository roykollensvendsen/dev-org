"""The quality profile: layers, module depth, limits and grade cuts (ADR-DEV-040, issue #1686).

dev-org ships one profile, "clean", with the values the approved Quality tab
demo used. A project overrides any of them in a ``[quality]`` table of its own
settings file, ``.devorg/quality.toml`` in the checkout, without changing code.
A profile with no layers, or whose layers name none of the measured modules,
lets the levels be worked out from the import graph instead.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

#: The project's quality settings, relative to the checkout's root.
SETTINGS_FILE = ".devorg/quality.toml"

_CLEAN_MEMBERS = {
    # The store of records, and the generation record's shape (issue #2229).
    "state": "state",
    # Reads dev-org's own backup of old issues and pull requests (issue #4372).
    "backlog": "state",
    # Runs one plain git command; imports nothing from dev-org (issue #3382).
    "git_run": "support",
    # Fits a printed line to the screen; imports nothing from dev-org (issue #4203).
    "text_fit": "support",
    # Draws the moving line of a slow wait; imports nothing from dev-org (issue #5577).
    "wait_line": "support",
    # Small helpers the core, the agents or the entries read; each imports at
    # most the store, so they sit at the bottom by name, not by default (issue #4882).
    "access_levels": "support",
    "graph": "support",
    "hub_init": "support",
    "hub_repo": "support",
    "identity": "support",
    "issued_tokens": "support",
    "knowledge": "support",
    "profile": "support",
    "redaction": "support",
    # Runs one gh command and mints the app's token; the gateway's client uses it too (issue #5480).
    "gh_token": "support",
    # Reads the loop's trace file; it imports only the store, and left follow
    # so its readers stop reaching the follow view (issue #5510).
    "trace_records": "support",
    "policy": "policy",
    "agents": "agents",
    "gateway": "gateway",
    "providers": "machines",
    # Runs work on a node; it reads its places from below the core (issue #2239).
    "runtime": "machines",
    "core": "core",
    # Composes the loop's services.
    "service": "service",
    # The answers a command gives that are not results; the services raise
    # them and the shell prints them (issue #2229).
    "cli_errors": "service",
    # The seamed attempts are composition, beside the service they left
    # (docs/design/module-map.md, slice S9, issue #2014).
    "attempts": "service",
    # The loop wiring is composition too (module map, slice S11); left out, it
    # fell to the bottom layer and every import it took from the service it
    # left counted as upward.
    "loop_wiring": "service",
    "settings": "service",
    "follow": "service",
    # Starts, stops and watches the loop.
    "loop_control": "service",
    "reconcilers": "service",
    # Top-level modules placed by their job (issue #2219); left unnamed, each
    # fell to the bottom layer and its wiring imports counted as upward.
    # Builds a delivery's next attempt time from the flow and its limits.
    "attempt_time": "service",
    # Loads and saves the stored attempts, so a stop takes no engine run along (issue #4489).
    "attempt_records": "service",
    # Tells the loop and the doctor whether the running checkout is behind main.
    "checkout_staleness": "service",
    # Chooses the engine a loop delivery runs on, from labels and past attempts.
    "engine_choice": "service",
    # The one door the lane and place commands ask about engines (issue #3386).
    "engine_facts": "service",
    # Sums from the trace what the OpenCode deliveries spent today (issue #2545).
    "engine_spend": "service",
    # Picks the runtime and the providers behind the core's machines door (issue #3502).
    "machines_choice": "service",
    # Picks the SSH adapter the deploy command reaches another machine by (issue #3596).
    "host_choice": "service",
    # Runs the loop's own gh calls as the GitHub App, handing the gateway its key.
    "gh_auth": "service",
    # Runs those gh calls through the gateway with gh_auth's token (issue #5308).
    "gh_app_run": "service",
    # Reads a hub's facts from its settings for the core's hub checks.
    "hub_facts": "service",
    # Opens the hub's durable record store for every caller (issue #4219).
    "hub_store": "service",
    # Rebuilds the quality history from main's past commits, for the quality command.
    "quality_backfill": "service",
    # Picks the language reader the quality command measures a checkout with (issue #3600).
    "quality_reading": "service",
    # Measures main again after each merge, in the background of the work command.
    "quality_refresh": "commands",
    # Turns loop, delivery and merge events into journal records.
    "sinks": "service",
    # Decides who may steer a running session and records the steer's evidence.
    "steer": "service",
    # Hands the core's housekeeping the hub and engine pieces it needs.
    "workspace_wiring": "service",
    # Builds the scenario commands' board and case watch (issue #3609).
    "scenario_wiring": "service",
    # Builds the board and pull request adapters the reading commands use (issue #3685).
    "board_wiring": "service",
    # Lets the work command's look pick from the stored tasks when GitHub is down (issue #4301).
    "stored_board_wiring": "service",
    "stuck_pr_wiring": "service",
    # The entry service, cut out of the service module (issue #4775); it is service code.
    "entry_service": "service",
    # Starts and guards a delivery: loop start-up, disk pause, refusals (issue #4846).
    "delivery_wiring": "service",
    # Builds the per-delivery work measure the board loop asks (issue #3884).
    "delivery_work_wiring": "service",
    # Builds the folder adapters and scripted engine of one seamed look (issue #3823).
    "look_wiring": "service",
    # Hands the commands the engine session history reader (issue #4035).
    "session_history_wiring": "service",
    # Reads an exported task file and saves it for the import command (issue #4328).
    "work_import_wiring": "service",
    # Writes the board loop's own events to its journal (issue #4488).
    "loop_events": "service",
    # Draws a delivery's tmux windows for the service and the loop's tick (issue #4488).
    "tmux_view": "service",
    "commands": "commands",
    "cli": "commands",
    "cli_shell": "commands",
    "cli_view": "commands",
    "command_options": "commands",
    "command_positionals": "commands",
    "completion": "commands",
    "tui": "tui",
    "voice": "voice",
    "rest": "api",
    "mcp": "api",
} | {
    f"core.{name}": "core-common"
    for name in (
        # The contracts the core defines and adapters fulfil (ADR-DEV-043).
        "adapter_contracts",
        "labels",
        "branches",
        "board",
        # The board's file rules, moved out of the board (issue #2143).
        "board_files",
        # The issues the open pull requests hold, moved out of the board (issue #4075).
        "board_holds",
        "board_states",
        # The checkout's position the loop and the staleness probes share (t-GH-4278).
        "checkout_status",
        "lifecycle",
        "slice_parser",
        # The circle walk the board asks of a slice's waits (issue #4999).
        "issue_circle",
        # The demo a view issue follows (issue #3245), and the marks it shares
        # with the slice grammar (issue #3370).
        "view_demo",
        "demo_marks",
        # The parse with the demo rule added, kept out of the parser (issue #5307).
        "slice_faults",
        # Which experts an issue names, read for the gateway's line counts (issue #5480).
        "expert_names",
        "verdicts",
        "actual_files",
        "dependency_graph",
        "junit_results",
        # The cargo test results a Rust delivery is ticked by (issue #3171).
        "cargo_results",
        "generation_lock",
        "main_runs",
        "delivery_error",
        # The delivery author's identity (GIT-R9), read by the look wiring and
        # the worktree helpers without leaning on the delivery runner.
        "delivery_identity",
        # Backlog rules that read only core-common, so the agents' adapters
        # may follow them without importing upward (issue #1976).
        "backlog_refill",
        # The refill's hotspot cleanups, moved out of the agents (issue #3610).
        "refill_hotspots",
        # The refill's same-title repeat rule, read only by the refill (issue #4082).
        "refill_titles",
        # The requirements the refill's brief lists, and the check of which no epic names (issue #4523).
        "refill_spec",
        "spec_coverage",
        "decision_hold",
        "backlog_groom",
        # The blockers ready issues wait on, read by the groom and the loop (issue #3606).
        "waiting_blockers",
        "released_split",
        # The value types and text the GitHub hand-back adapters share with the
        # loop's red-CI and sent-back rules (issue #1975).
        "red_runs",
        "sent_back",
        # The comments a rework reads, which the GitHub adapter builds (issue #3699).
        "rework_comments",
        # The places values and the [limits] parser the runtime reads (issue #3473).
        "places",
        # The machines contracts and job values the providers read (issue #3502).
        "machines_door",
        # The cost sum and money text the log and the flow views share (issue #5716).
        "money",
        # The optional parts the local checks install, as CI does (issue #5846).
        "check_extras",
    )
}
_CLEAN_RANKS = {
    "state": 0,
    "support": 0,
    "policy": 1,
    "core-common": 1,
    "agents": 2,
    "gateway": 2,
    "machines": 2,
    "core": 3,
    "service": 4,
    "commands": 5,
    "tui": 5,
    "voice": 5,
    "api": 5,
}
#: The order the module map names inside a layer, bottom first ("May use" in
#: docs/design/module-map.md). The map's board is a core-common module here.
_CLEAN_SUBLEVELS = {
    "core": (
        ("core.log", "core.workspace", "core.comments"),
        ("core.delivery", "core.merge", "core.split", "core.report", "core.views"),
        ("core.board_loop",),
    ),
}
#: Per layer, the other layers it may import (epic #3322, issue #3326): the
#: interfaces take the service layer and the foundation, the adapters the core's
#: contracts and the foundation, and the core no adapter layer.
_FOUNDATION = ("state", "support", "policy", "core-common")
_CLEAN_PATHS = {
    "state": ("support",),
    "support": ("state",),
    "policy": ("state", "support"),
    "core-common": ("state", "support", "policy"),
    "agents": _FOUNDATION,
    "gateway": _FOUNDATION,
    "machines": _FOUNDATION,
    "core": _FOUNDATION,
    "service": (*_FOUNDATION, "agents", "gateway", "machines", "core"),
    "commands": ("service", *_FOUNDATION),
    "tui": ("service", *_FOUNDATION),
    "voice": ("service", *_FOUNDATION),
    "api": ("service", *_FOUNDATION),
}
#: The folders of ADR-DEV-047 that group every entry they hold: each file or
#: package directly inside one is a module of its own, as in ``split`` today.
_EVERY_ENTRY = (
    "adapters.machines",
    "core.board",
    "core.board.issues",
    "core.board.loop",
    "core.board.store",
    "core.delivery.attempts",
    "core.delivery.checks",
    "core.delivery.failures",
    "core.delivery.steps",
    "core.delivery.workspace",
    "core.generation",
    "core.generation.build",
    "core.generation.extensions",
    "core.generation.judge",
    "core.generation.scenarios",
    "core.generation.switch",
    "core.merge.ci",
    "core.merge.drafts",
    "core.merge.gate",
    "core.merge.main_watch",
    "core.merge.steps",
    "core.observe",
    "core.observe.flow",
    "core.observe.graph",
    "core.observe.log",
    "core.observe.quality",
    "core.observe.report",
    "core.observe.views",
    "core.observe.watch",
    "core.plan",
    "core.plan.groom",
    "core.plan.modules",
    "core.plan.repository",
    "core.plan.slices",
    "core.plan.spec",
    "core.run",
    "core.run.machines",
    "core.run.sessions",
    "entries.api",
    "entries.cli",
    "entries.commands",
    "entries.commands.iteration",
    "foundation.archive",
    "foundation.support",
    "model.backlog",
    "model.board",
    "model.contracts",
    "model.machines",
    "model.names",
    "model.results",
    "model.slices",
    "service.board",
    "service.delivery",
    "service.hosts",
    "service.journal",
    "service.loop",
)
#: The folders that group only the entries named. A name ending in "/" is
#: grouped only as a folder: the five layer folders hold only their domain
#: folders, so a project's own ``model`` or ``service`` package stays one
#: module, and ``core.delivery`` and ``core.merge`` are one package each
#: today (``core/delivery/checks.py`` stays in it) and later hold only these
#: sub-folders. The others are a package that also holds the named modules
#: beside its own files: ``foundation/state/`` keeps the trace reader, a
#: command's folder keeps the parts of that one verb.
_NAMED_ENTRIES = {
    "adapters": ("agents/", "gateway/", "machines/"),
    "core.delivery": ("attempts/", "checks/", "failures/", "steps/", "workspace/"),
    "core.merge": ("ci/", "drafts/", "gate/", "main_watch/", "steps/"),
    "entries": ("api/", "cli/", "commands/", "tui/", "voice/"),
    "entries.commands.check": ("check_gates_timed", "check_plan", "check_speed", "check_workers"),
    "entries.commands.deliver": ("deliver_guard",),
    "entries.commands.diagnose": ("diagnosis_wiring",),
    "entries.commands.flow": ("flow_hourly", "flow_lessons", "flow_pace"),
    "entries.commands.graph": ("graph_detail",),
    "entries.commands.inbox": ("outside_inbox",),
    "entries.commands.log": ("log_follow",),
    "entries.commands.merge": ("merge_step_wiring",),
    "entries.commands.message": ("message_wiring",),
    "entries.commands.quality": ("coupling_wiring",),
    "entries.commands.scenario": ("scenario_run",),
    "entries.commands.show": ("show_kept_pull",),
    "entries.commands.spec_check": ("spec_touches_files",),
    "entries.commands.stats": (
        "stats_bottleneck",
        "stats_checks",
        "stats_github",
        "stats_models",
        "stats_repairs",
        "stats_series",
    ),
    "entries.commands.stop": ("stop_continuation", "stop_issue", "stop_issue_wiring"),
    "entries.commands.transcript": ("transcript_journal",),
    "entries.commands.work": (
        "already_on_main",
        "credit_wiring",
        "engine_lanes_wiring",
        "evidence_split",
        "groom_apply",
        "loop_drain",
        "loop_once",
        "loop_stop_reason",
        "node_work",
        "node_work_wiring",
        "quiet_wiring",
        "refill_wiring",
        "rented_lanes",
        "rented_places",
        "repeat_wiring",
        "retry_wiring",
        "shared_failure_wiring",
        "silence_wiring",
        "work_groom",
        "work_import",
        "workspace_round",
    ),
    "foundation": ("archive/", "policy/", "state/", "support/"),
    "foundation.state": ("trace_records",),
    "model": ("backlog/", "board/", "contracts/", "machines/", "names/", "results/", "slices/"),
    "service": ("board/", "delivery/", "hosts/", "journal/", "loop/", "settings/"),
}
#: Every folder that only groups (ADR-DEV-047, rule 6), the layer folder
#: ``core`` included; an empty tuple groups every entry.
_CLEAN_GROUPS: dict[str, tuple[str, ...]] = {"core": ()} | dict.fromkeys(_EVERY_ENTRY, ()) | _NAMED_ENTRIES
_CLEAN_LIMITS = {"big_file": 800, "long_function": 80, "complex": 10}
_CLEAN_CUTS = {
    "complexity": (2.0, 4.0, 7.0, 12.0),
    "coupling": (0.0, 2.0, 5.0, 10.0),
    # the system's coupling, in percent propagation cost (issue #4150)
    "propagation": (3.0, 5.0, 8.0, 12.0),
    "coverage": (90.0, 80.0, 70.0, 60.0),
    "size": (0.0, 10.0, 25.0, 50.0),
}


@dataclass(frozen=True)
class Profile:
    """Which layers exist, what a module is, and how each measure is graded.

    ``members`` maps a module or its top folder to a layer; ``ranks`` orders
    the layers (an import to a higher rank is upward). ``split`` names the
    folders whose files or sub-folders each count as their own module.
    ``groups`` names the folders that only group (ADR-DEV-047, rule 6): the
    measure looks through them, so moving a module into one keeps it a module.
    """

    name: str = "clean"
    version: int = 1
    members: dict[str, str] = field(default_factory=lambda: dict(_CLEAN_MEMBERS))
    ranks: dict[str, int] = field(default_factory=lambda: dict(_CLEAN_RANKS))
    default_layer: str = "support"
    split: tuple[str, ...] = ("core", "commands")
    #: Per dotted folder that only groups, the entries it groups; empty for every entry (ADR-DEV-047).
    groups: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(_CLEAN_GROUPS))
    #: Per layer, the order the module map gives its modules, bottom first (issue #3006).
    sublevels: dict[str, tuple[tuple[str, ...], ...]] = field(default_factory=lambda: dict(_CLEAN_SUBLEVELS))
    #: Per layer, the other layers it may import; empty when the paths are not set up (issue #3326).
    paths: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(_CLEAN_PATHS))
    limits: dict[str, int] = field(default_factory=lambda: dict(_CLEAN_LIMITS))
    cuts: dict[str, tuple[float, ...]] = field(default_factory=lambda: dict(_CLEAN_CUTS))
    overall: tuple[str, ...] = ("complexity", "coupling", "coverage", "size")
    #: How many cleanup issues from the quality measurement may be open at once:
    #: one for each of the loop's four lanes (issue #3655).
    cleanup_limit: int = 4
    #: The files every reachable file is reached from: the command line's and the plug-in's (issue #5703).
    entries: tuple[str, ...] = ("cli.py", "voice/plugin.py")

    def has_layers(self) -> bool:
        """True when the profile names any layer at all."""
        return bool(self.ranks)

    def layer_of(self, module: str) -> str:
        """The layer the profile puts ``module`` in: its own entry, else its top folder's."""
        if module in self.members:
            return self.members[module]
        return self.members.get(module.split(".", maxsplit=1)[0], self.default_layer)

    def is_group(self, folder: str) -> bool:
        """True when the dotted ``folder`` only groups: a split folder or a declared grouping folder."""
        return folder in self.split or folder in self.groups

    def groups_entry(self, folder: str, entry: str, *, is_folder: bool) -> bool:
        """True when ``entry`` directly inside the dotted ``folder`` is a module or grouping folder itself.

        A split folder, or a grouping folder that names no entries, groups
        every entry; otherwise only the named ones, and a name ending in "/"
        only when ``entry`` is a folder.
        """
        if folder in self.split:
            return True
        names = self.groups.get(folder)
        if names is None:
            return False
        return not names or entry in names or (is_folder and f"{entry}/" in names)

    def names_any(self, modules: set[str]) -> bool:
        """True when a layer of the profile holds at least one of ``modules``."""
        return any(self.layer_of(m) != self.default_layer for m in modules)


CLEAN = Profile()


def from_table(table: dict[str, Any], base: Profile = CLEAN) -> Profile:
    """``base`` with the values of a ``[quality]`` settings table laid over it.

    ``layers`` replaces the ranks (an empty table means "work them out from
    the imports"); ``layers`` or ``split`` empty the grouping folders, which
    ``groups`` replaces; ``members`` replaces the module-to-layer map; ``limits``
    and ``cuts`` override single entries; ``overall`` lists the graded
    measures that make up the overall grade.
    """
    changes = _single_values(table) | _placement(table) | _grouping(table)
    limits = {str(k): int(v) for k, v in dict(table.get("limits", {})).items()}
    cuts = {str(k): tuple(float(c) for c in v) for k, v in dict(table.get("cuts", {})).items()}
    return replace(base, **changes, limits=base.limits | limits, cuts=base.cuts | cuts)


def _single_values(table: dict[str, Any]) -> dict[str, Any]:
    """The settings that replace one whole value of the profile, only those ``table`` names."""
    changes: dict[str, Any] = {k: table[k] for k in ("name", "version", "default_layer") if k in table}
    changes |= {k: tuple(table[k]) for k in ("split", "overall") if k in table}
    if "cleanup_limit" in table:
        changes["cleanup_limit"] = int(table["cleanup_limit"])
    return changes


def _placement(table: dict[str, Any]) -> dict[str, Any]:
    """The layers' ranks and each module's layer; new layers alone empty the old module map."""
    changes: dict[str, Any] = {}
    if "layers" in table:
        changes["ranks"] = {str(k): int(v) for k, v in dict(table["layers"]).items()}
        changes["members"] = {}
        changes["paths"] = {}
    if "paths" in table:
        changes["paths"] = {str(k): tuple(str(t) for t in v) for k, v in dict(table["paths"]).items()}
    if "members" in table:
        changes["members"] = {str(k): str(v) for k, v in dict(table["members"]).items()}
    return changes


def _grouping(table: dict[str, Any]) -> dict[str, Any]:
    """The folders that only group; a project that sets its own layers or split folders starts with none."""
    if "groups" in table:
        return {"groups": {str(k): tuple(str(e) for e in v) for k, v in dict(table["groups"]).items()}}
    # dev-org's own grouping folders mean nothing in a project that sets its own shape.
    return {"groups": {}} if "layers" in table or "split" in table else {}


def load(checkout: Path) -> Profile:
    """The profile of the project at ``checkout``: "clean" with the project's overrides."""
    path = checkout / SETTINGS_FILE
    if not path.is_file():
        return CLEAN
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    table = data.get("quality", {})
    return from_table(dict(table)) if isinstance(table, dict) else CLEAN
