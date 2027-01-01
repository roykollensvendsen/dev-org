"""Core module: plans from the board, distributes work, manages reservations.

The organization core knows the agent adapter's contract, not the engine's
internal protocol (section 3.1). It owns the use case and asks the gateway
for external changes; it never calls a board, Git, CI, or other external
target directly.

Each part is imported on first use, not with the package: reading one small
file used to load nearly the whole core, so nothing the core imports could
import a core file back (issue #3385).
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.core.board.issues.work_view import STALE_AFTER, WorkView
    from dev_org.core.board.loop.board_loop import BoardLoop
    from dev_org.core.board.loop.scheduler import ImprovementBudget, Scheduler
    from dev_org.core.board.loop.startup import ProjectMapping, RepoFacts, StartupAdapter, StartupOperation
    from dev_org.core.delivery.attempts.handover import HandoverError, HandoverService
    from dev_org.core.delivery.checks.test_planner import (
        CheckReuse,
        Diff,
        MutationPlan,
        SelectionPlanner,
        TestSelection,
    )
    from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
    from dev_org.core.generation.extensions.extensions import Extension, ExtensionLifecycle
    from dev_org.core.generation.extensions.manifest import (
        MANIFEST_VERSION,
        ContractRequirement,
        ExtensionManifest,
        HealthCheck,
        ManifestKind,
        ManifestLoader,
        ManifestRefusedError,
    )
    from dev_org.core.generation.judge.evaluation import (
        CountingCi,
        ReplayEvaluator,
        ReplayEvent,
        ReplayReport,
    )
    from dev_org.core.generation.switch.activation import (
        ActivationGates,
        ActivationRefusedError,
        ActivationService,
        ActiveVersion,
    )
    from dev_org.core.generation.switch.candidate import CandidateEnvironment, CandidateSnapshot
    from dev_org.core.generation.switch.change_frame import (
        ChangeDecision,
        ChangeFrame,
        ChangeProposal,
        PolicyController,
        PromotionService,
    )
    from dev_org.core.generation.switch.generation_switch import (
        CD_LINE,
        START_LINE,
        STOP_LINE,
        Home,
        four_lines,
        judge_in_temporary_home,
        link_line,
        needs_you_item,
        qualified_record,
        refused_record,
        say_for,
        switch_block,
        temporary_home,
    )
    from dev_org.core.merge.ci.ci_waiting import CiWaiter
    from dev_org.core.merge.gate.risk import (
        DEFAULT_RISK_RULES,
        DEFAULT_RULES_VERSION,
        RiskClassifier,
        RiskRules,
        effective,
        independent_review_required,
        risk_section,
    )
    from dev_org.core.observe.log.log import FileLogStore, LoopLog
    from dev_org.core.observe.log.log.schema import (
        InvalidRecordError,
        LogRecord,
        OperatorLogWriteRefusedError,
        make_record,
    )
    from dev_org.core.plan.spec.epic_bootstrap import MARKER, DuplicateEpicError, EpicBoard, EpicBootstrap
    from dev_org.core.run.machines.node_lease import LeaseRefusedError, LeaseState, NodeLeaseService
    from dev_org.core.run.machines.node_status import NodeStatusService, NodeStatusView
    from dev_org.core.run.machines.nodes import NodeRegistry, NodeStatus, TaskRequirements, WorkerNode
    from dev_org.core.run.machines.parallel import (
        ContractChange,
        ParallelAssignmentService,
        Workspace,
        WorkspaceConflictError,
    )
    from dev_org.core.run.machines.snapshot import (
        PROGRAM_VERSION,
        SNAPSHOT_SCHEMA,
        Snapshot,
        SnapshotRefusedError,
        SnapshotService,
    )
    from dev_org.core.run.sessions.lead_session import (
        FROM_OPERATOR,
        LEAD_KIND,
        LeadService,
        LeadSession,
        LeadStore,
        WordsDecision,
        WordsSink,
        classify_words,
    )
    from dev_org.core.run.sessions.tmux import TmuxSessions
    from dev_org.foundation.state.models import Reservation, Task
    from dev_org.model.board.board import (
        BoardIssue,
        eligible,
        open_dependencies,
        ready_reasons,
        select,
    )
    from dev_org.model.board.board_files import has_expected_files
    from dev_org.model.board.lifecycle import TaskLifecycle
    from dev_org.model.names.labels import READY_LABEL

#: Which module holds each name the package offers.
_HOME = {
    "ActivationGates": "dev_org.core.generation.switch.activation",
    "ActivationRefusedError": "dev_org.core.generation.switch.activation",
    "ActivationService": "dev_org.core.generation.switch.activation",
    "ActiveVersion": "dev_org.core.generation.switch.activation",
    "READY_LABEL": "dev_org.model.names.labels",
    "BoardIssue": "dev_org.model.board.board",
    "eligible": "dev_org.model.board.board",
    "has_expected_files": "dev_org.model.board.board_files",
    "open_dependencies": "dev_org.model.board.board",
    "ready_reasons": "dev_org.model.board.board",
    "select": "dev_org.model.board.board",
    "BoardLoop": "dev_org.core.board.loop.board_loop",
    "CandidateEnvironment": "dev_org.core.generation.switch.candidate",
    "CandidateSnapshot": "dev_org.core.generation.switch.candidate",
    "ChangeDecision": "dev_org.core.generation.switch.change_frame",
    "ChangeFrame": "dev_org.core.generation.switch.change_frame",
    "ChangeProposal": "dev_org.core.generation.switch.change_frame",
    "PolicyController": "dev_org.core.generation.switch.change_frame",
    "PromotionService": "dev_org.core.generation.switch.change_frame",
    "CiWaiter": "dev_org.core.merge.ci.ci_waiting",
    "DeliveryError": "dev_org.core.delivery.steps.delivery",
    "DeliveryRunner": "dev_org.core.delivery.steps.delivery",
    "MARKER": "dev_org.core.plan.spec.epic_bootstrap",
    "DuplicateEpicError": "dev_org.core.plan.spec.epic_bootstrap",
    "EpicBoard": "dev_org.core.plan.spec.epic_bootstrap",
    "EpicBootstrap": "dev_org.core.plan.spec.epic_bootstrap",
    "CountingCi": "dev_org.core.generation.judge.evaluation",
    "ReplayEvaluator": "dev_org.core.generation.judge.evaluation",
    "ReplayEvent": "dev_org.core.generation.judge.evaluation",
    "ReplayReport": "dev_org.core.generation.judge.evaluation",
    "Extension": "dev_org.core.generation.extensions.extensions",
    "ExtensionLifecycle": "dev_org.core.generation.extensions.extensions",
    "CD_LINE": "dev_org.core.generation.switch.generation_switch",
    "START_LINE": "dev_org.core.generation.switch.generation_switch",
    "STOP_LINE": "dev_org.core.generation.switch.generation_switch",
    "Home": "dev_org.core.generation.switch.generation_switch",
    "four_lines": "dev_org.core.generation.switch.generation_switch",
    "judge_in_temporary_home": "dev_org.core.generation.switch.generation_switch",
    "link_line": "dev_org.core.generation.switch.generation_switch",
    "needs_you_item": "dev_org.core.generation.switch.generation_switch",
    "qualified_record": "dev_org.core.generation.switch.generation_switch",
    "refused_record": "dev_org.core.generation.switch.generation_switch",
    "say_for": "dev_org.core.generation.switch.generation_switch",
    "switch_block": "dev_org.core.generation.switch.generation_switch",
    "temporary_home": "dev_org.core.generation.switch.generation_switch",
    "HandoverError": "dev_org.core.delivery.attempts.handover",
    "HandoverService": "dev_org.core.delivery.attempts.handover",
    "FROM_OPERATOR": "dev_org.core.run.sessions.lead_session",
    "LEAD_KIND": "dev_org.core.run.sessions.lead_session",
    "LeadService": "dev_org.core.run.sessions.lead_session",
    "LeadSession": "dev_org.core.run.sessions.lead_session",
    "LeadStore": "dev_org.core.run.sessions.lead_session",
    "WordsDecision": "dev_org.core.run.sessions.lead_session",
    "WordsSink": "dev_org.core.run.sessions.lead_session",
    "classify_words": "dev_org.core.run.sessions.lead_session",
    "TaskLifecycle": "dev_org.model.board.lifecycle",
    "FileLogStore": "dev_org.core.observe.log.log",
    "LoopLog": "dev_org.core.observe.log.log",
    "InvalidRecordError": "dev_org.core.observe.log.log.schema",
    "LogRecord": "dev_org.core.observe.log.log.schema",
    "OperatorLogWriteRefusedError": "dev_org.core.observe.log.log.schema",
    "make_record": "dev_org.core.observe.log.log.schema",
    "MANIFEST_VERSION": "dev_org.core.generation.extensions.manifest",
    "ContractRequirement": "dev_org.core.generation.extensions.manifest",
    "ExtensionManifest": "dev_org.core.generation.extensions.manifest",
    "HealthCheck": "dev_org.core.generation.extensions.manifest",
    "ManifestKind": "dev_org.core.generation.extensions.manifest",
    "ManifestLoader": "dev_org.core.generation.extensions.manifest",
    "ManifestRefusedError": "dev_org.core.generation.extensions.manifest",
    "LeaseRefusedError": "dev_org.core.run.machines.node_lease",
    "LeaseState": "dev_org.core.run.machines.node_lease",
    "NodeLeaseService": "dev_org.core.run.machines.node_lease",
    "NodeStatusService": "dev_org.core.run.machines.node_status",
    "NodeStatusView": "dev_org.core.run.machines.node_status",
    "NodeRegistry": "dev_org.core.run.machines.nodes",
    "NodeStatus": "dev_org.core.run.machines.nodes",
    "TaskRequirements": "dev_org.core.run.machines.nodes",
    "WorkerNode": "dev_org.core.run.machines.nodes",
    "ContractChange": "dev_org.core.run.machines.parallel",
    "ParallelAssignmentService": "dev_org.core.run.machines.parallel",
    "Workspace": "dev_org.core.run.machines.parallel",
    "WorkspaceConflictError": "dev_org.core.run.machines.parallel",
    "DEFAULT_RISK_RULES": "dev_org.core.merge.gate.risk",
    "DEFAULT_RULES_VERSION": "dev_org.core.merge.gate.risk",
    "RiskClassifier": "dev_org.core.merge.gate.risk",
    "RiskRules": "dev_org.core.merge.gate.risk",
    "effective": "dev_org.core.merge.gate.risk",
    "independent_review_required": "dev_org.core.merge.gate.risk",
    "risk_section": "dev_org.core.merge.gate.risk",
    "ImprovementBudget": "dev_org.core.board.loop.scheduler",
    "Scheduler": "dev_org.core.board.loop.scheduler",
    "PROGRAM_VERSION": "dev_org.core.run.machines.snapshot",
    "SNAPSHOT_SCHEMA": "dev_org.core.run.machines.snapshot",
    "Snapshot": "dev_org.core.run.machines.snapshot",
    "SnapshotRefusedError": "dev_org.core.run.machines.snapshot",
    "SnapshotService": "dev_org.core.run.machines.snapshot",
    "ProjectMapping": "dev_org.core.board.loop.startup",
    "RepoFacts": "dev_org.core.board.loop.startup",
    "StartupAdapter": "dev_org.core.board.loop.startup",
    "StartupOperation": "dev_org.core.board.loop.startup",
    "CheckReuse": "dev_org.core.delivery.checks.test_planner",
    "Diff": "dev_org.core.delivery.checks.test_planner",
    "MutationPlan": "dev_org.core.delivery.checks.test_planner",
    "SelectionPlanner": "dev_org.core.delivery.checks.test_planner",
    "TestSelection": "dev_org.core.delivery.checks.test_planner",
    "TmuxSessions": "dev_org.core.run.sessions.tmux",
    "STALE_AFTER": "dev_org.core.board.issues.work_view",
    "WorkView": "dev_org.core.board.issues.work_view",
    "Reservation": "dev_org.foundation.state.models",
    "Task": "dev_org.foundation.state.models",
}


def __getattr__(name: str) -> object:
    """Import the module that holds ``name`` the first time it is asked for."""
    home = _HOME.get(name)
    if home is None:
        message = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(message)
    value = getattr(importlib.import_module(home), name)
    globals()[name] = value
    return value


__all__ = [
    "CD_LINE",
    "DEFAULT_RISK_RULES",
    "DEFAULT_RULES_VERSION",
    "FROM_OPERATOR",
    "LEAD_KIND",
    "MANIFEST_VERSION",
    "MARKER",
    "PROGRAM_VERSION",
    "READY_LABEL",
    "SNAPSHOT_SCHEMA",
    "STALE_AFTER",
    "START_LINE",
    "STOP_LINE",
    "ActivationGates",
    "ActivationRefusedError",
    "ActivationService",
    "ActiveVersion",
    "BoardIssue",
    "BoardLoop",
    "CandidateEnvironment",
    "CandidateSnapshot",
    "ChangeDecision",
    "ChangeFrame",
    "ChangeProposal",
    "CheckReuse",
    "CiWaiter",
    "ContractChange",
    "ContractRequirement",
    "CountingCi",
    "DeliveryError",
    "DeliveryRunner",
    "Diff",
    "DuplicateEpicError",
    "EpicBoard",
    "EpicBootstrap",
    "Extension",
    "ExtensionLifecycle",
    "ExtensionManifest",
    "FileLogStore",
    "HandoverError",
    "HandoverService",
    "HealthCheck",
    "Home",
    "ImprovementBudget",
    "InvalidRecordError",
    "LeadService",
    "LeadSession",
    "LeadStore",
    "LeaseRefusedError",
    "LeaseState",
    "LogRecord",
    "LoopLog",
    "ManifestKind",
    "ManifestLoader",
    "ManifestRefusedError",
    "MutationPlan",
    "NodeLeaseService",
    "NodeRegistry",
    "NodeStatus",
    "NodeStatusService",
    "NodeStatusView",
    "OperatorLogWriteRefusedError",
    "ParallelAssignmentService",
    "PolicyController",
    "ProjectMapping",
    "PromotionService",
    "ReplayEvaluator",
    "ReplayEvent",
    "ReplayReport",
    "RepoFacts",
    "Reservation",
    "RiskClassifier",
    "RiskRules",
    "Scheduler",
    "SelectionPlanner",
    "Snapshot",
    "SnapshotRefusedError",
    "SnapshotService",
    "StartupAdapter",
    "StartupOperation",
    "Task",
    "TaskLifecycle",
    "TaskRequirements",
    "TestSelection",
    "TmuxSessions",
    "WordsDecision",
    "WordsSink",
    "WorkView",
    "WorkerNode",
    "Workspace",
    "WorkspaceConflictError",
    "classify_words",
    "effective",
    "eligible",
    "four_lines",
    "has_expected_files",
    "independent_review_required",
    "judge_in_temporary_home",
    "link_line",
    "make_record",
    "needs_you_item",
    "open_dependencies",
    "qualified_record",
    "ready_reasons",
    "refused_record",
    "risk_section",
    "say_for",
    "select",
    "switch_block",
    "temporary_home",
]
