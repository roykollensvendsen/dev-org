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
    from dev_org.core.activation import (
        ActivationGates,
        ActivationRefusedError,
        ActivationService,
        ActiveVersion,
    )
    from dev_org.core.board import (
        BoardIssue,
        eligible,
        open_dependencies,
        ready_reasons,
        select,
    )
    from dev_org.core.board_files import has_expected_files
    from dev_org.core.board_loop import BoardLoop
    from dev_org.core.candidate import CandidateEnvironment, CandidateSnapshot
    from dev_org.core.change_frame import (
        ChangeDecision,
        ChangeFrame,
        ChangeProposal,
        PolicyController,
        PromotionService,
    )
    from dev_org.core.ci_waiting import CiWaiter
    from dev_org.core.delivery import DeliveryError, DeliveryRunner
    from dev_org.core.epic_bootstrap import MARKER, DuplicateEpicError, EpicBoard, EpicBootstrap
    from dev_org.core.evaluation import CountingCi, ReplayEvaluator, ReplayEvent, ReplayReport
    from dev_org.core.extensions import Extension, ExtensionLifecycle
    from dev_org.core.generation_switch import (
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
    from dev_org.core.handover import HandoverError, HandoverService
    from dev_org.core.labels import READY_LABEL
    from dev_org.core.lead_session import (
        FROM_OPERATOR,
        LEAD_KIND,
        LeadService,
        LeadSession,
        LeadStore,
        WordsDecision,
        WordsSink,
        classify_words,
    )
    from dev_org.core.lifecycle import TaskLifecycle
    from dev_org.core.log import FileLogStore, LoopLog
    from dev_org.core.log.schema import (
        InvalidRecordError,
        LogRecord,
        OperatorLogWriteRefusedError,
        make_record,
    )
    from dev_org.core.manifest import (
        MANIFEST_VERSION,
        ContractRequirement,
        ExtensionManifest,
        HealthCheck,
        ManifestKind,
        ManifestLoader,
        ManifestRefusedError,
    )
    from dev_org.core.node_lease import LeaseRefusedError, LeaseState, NodeLeaseService
    from dev_org.core.node_status import NodeStatusService, NodeStatusView
    from dev_org.core.nodes import NodeRegistry, NodeStatus, TaskRequirements, WorkerNode
    from dev_org.core.parallel import (
        ContractChange,
        ParallelAssignmentService,
        Workspace,
        WorkspaceConflictError,
    )
    from dev_org.core.risk import (
        DEFAULT_RISK_RULES,
        DEFAULT_RULES_VERSION,
        RiskClassifier,
        RiskRules,
        effective,
        independent_review_required,
        risk_section,
    )
    from dev_org.core.scheduler import ImprovementBudget, Scheduler
    from dev_org.core.snapshot import (
        PROGRAM_VERSION,
        SNAPSHOT_SCHEMA,
        Snapshot,
        SnapshotRefusedError,
        SnapshotService,
    )
    from dev_org.core.startup import ProjectMapping, RepoFacts, StartupAdapter, StartupOperation
    from dev_org.core.test_planner import CheckReuse, Diff, MutationPlan, SelectionPlanner, TestSelection
    from dev_org.core.tmux import TmuxSessions
    from dev_org.core.work_view import STALE_AFTER, WorkView
    from dev_org.state.models import Reservation, Task

#: Which module holds each name the package offers.
_HOME = {
    "ActivationGates": "dev_org.core.activation",
    "ActivationRefusedError": "dev_org.core.activation",
    "ActivationService": "dev_org.core.activation",
    "ActiveVersion": "dev_org.core.activation",
    "READY_LABEL": "dev_org.core.labels",
    "BoardIssue": "dev_org.core.board",
    "eligible": "dev_org.core.board",
    "has_expected_files": "dev_org.core.board_files",
    "open_dependencies": "dev_org.core.board",
    "ready_reasons": "dev_org.core.board",
    "select": "dev_org.core.board",
    "BoardLoop": "dev_org.core.board_loop",
    "CandidateEnvironment": "dev_org.core.candidate",
    "CandidateSnapshot": "dev_org.core.candidate",
    "ChangeDecision": "dev_org.core.change_frame",
    "ChangeFrame": "dev_org.core.change_frame",
    "ChangeProposal": "dev_org.core.change_frame",
    "PolicyController": "dev_org.core.change_frame",
    "PromotionService": "dev_org.core.change_frame",
    "CiWaiter": "dev_org.core.ci_waiting",
    "DeliveryError": "dev_org.core.delivery",
    "DeliveryRunner": "dev_org.core.delivery",
    "MARKER": "dev_org.core.epic_bootstrap",
    "DuplicateEpicError": "dev_org.core.epic_bootstrap",
    "EpicBoard": "dev_org.core.epic_bootstrap",
    "EpicBootstrap": "dev_org.core.epic_bootstrap",
    "CountingCi": "dev_org.core.evaluation",
    "ReplayEvaluator": "dev_org.core.evaluation",
    "ReplayEvent": "dev_org.core.evaluation",
    "ReplayReport": "dev_org.core.evaluation",
    "Extension": "dev_org.core.extensions",
    "ExtensionLifecycle": "dev_org.core.extensions",
    "CD_LINE": "dev_org.core.generation_switch",
    "START_LINE": "dev_org.core.generation_switch",
    "STOP_LINE": "dev_org.core.generation_switch",
    "Home": "dev_org.core.generation_switch",
    "four_lines": "dev_org.core.generation_switch",
    "judge_in_temporary_home": "dev_org.core.generation_switch",
    "link_line": "dev_org.core.generation_switch",
    "needs_you_item": "dev_org.core.generation_switch",
    "qualified_record": "dev_org.core.generation_switch",
    "refused_record": "dev_org.core.generation_switch",
    "say_for": "dev_org.core.generation_switch",
    "switch_block": "dev_org.core.generation_switch",
    "temporary_home": "dev_org.core.generation_switch",
    "HandoverError": "dev_org.core.handover",
    "HandoverService": "dev_org.core.handover",
    "FROM_OPERATOR": "dev_org.core.lead_session",
    "LEAD_KIND": "dev_org.core.lead_session",
    "LeadService": "dev_org.core.lead_session",
    "LeadSession": "dev_org.core.lead_session",
    "LeadStore": "dev_org.core.lead_session",
    "WordsDecision": "dev_org.core.lead_session",
    "WordsSink": "dev_org.core.lead_session",
    "classify_words": "dev_org.core.lead_session",
    "TaskLifecycle": "dev_org.core.lifecycle",
    "FileLogStore": "dev_org.core.log",
    "LoopLog": "dev_org.core.log",
    "InvalidRecordError": "dev_org.core.log.schema",
    "LogRecord": "dev_org.core.log.schema",
    "OperatorLogWriteRefusedError": "dev_org.core.log.schema",
    "make_record": "dev_org.core.log.schema",
    "MANIFEST_VERSION": "dev_org.core.manifest",
    "ContractRequirement": "dev_org.core.manifest",
    "ExtensionManifest": "dev_org.core.manifest",
    "HealthCheck": "dev_org.core.manifest",
    "ManifestKind": "dev_org.core.manifest",
    "ManifestLoader": "dev_org.core.manifest",
    "ManifestRefusedError": "dev_org.core.manifest",
    "LeaseRefusedError": "dev_org.core.node_lease",
    "LeaseState": "dev_org.core.node_lease",
    "NodeLeaseService": "dev_org.core.node_lease",
    "NodeStatusService": "dev_org.core.node_status",
    "NodeStatusView": "dev_org.core.node_status",
    "NodeRegistry": "dev_org.core.nodes",
    "NodeStatus": "dev_org.core.nodes",
    "TaskRequirements": "dev_org.core.nodes",
    "WorkerNode": "dev_org.core.nodes",
    "ContractChange": "dev_org.core.parallel",
    "ParallelAssignmentService": "dev_org.core.parallel",
    "Workspace": "dev_org.core.parallel",
    "WorkspaceConflictError": "dev_org.core.parallel",
    "DEFAULT_RISK_RULES": "dev_org.core.risk",
    "DEFAULT_RULES_VERSION": "dev_org.core.risk",
    "RiskClassifier": "dev_org.core.risk",
    "RiskRules": "dev_org.core.risk",
    "effective": "dev_org.core.risk",
    "independent_review_required": "dev_org.core.risk",
    "risk_section": "dev_org.core.risk",
    "ImprovementBudget": "dev_org.core.scheduler",
    "Scheduler": "dev_org.core.scheduler",
    "PROGRAM_VERSION": "dev_org.core.snapshot",
    "SNAPSHOT_SCHEMA": "dev_org.core.snapshot",
    "Snapshot": "dev_org.core.snapshot",
    "SnapshotRefusedError": "dev_org.core.snapshot",
    "SnapshotService": "dev_org.core.snapshot",
    "ProjectMapping": "dev_org.core.startup",
    "RepoFacts": "dev_org.core.startup",
    "StartupAdapter": "dev_org.core.startup",
    "StartupOperation": "dev_org.core.startup",
    "CheckReuse": "dev_org.core.test_planner",
    "Diff": "dev_org.core.test_planner",
    "MutationPlan": "dev_org.core.test_planner",
    "SelectionPlanner": "dev_org.core.test_planner",
    "TestSelection": "dev_org.core.test_planner",
    "TmuxSessions": "dev_org.core.tmux",
    "STALE_AFTER": "dev_org.core.work_view",
    "WorkView": "dev_org.core.work_view",
    "Reservation": "dev_org.state.models",
    "Task": "dev_org.state.models",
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
