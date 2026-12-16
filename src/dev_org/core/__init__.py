"""Core module: plans from the board, distributes work, manages reservations.

The organization core knows the agent adapter's contract, not the engine's
internal protocol (section 3.1). It owns the use case and asks the gateway
for external changes; it never calls a board, Git, CI, or other external
target directly.
"""

from dev_org.core.activation import ActivationGates, ActivationRefusedError, ActivationService, ActiveVersion
from dev_org.core.board import (
    READY_LABEL,
    BoardIssue,
    eligible,
    has_expected_files,
    open_dependencies,
    ready_reasons,
    select,
)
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
from dev_org.core.merge import (
    DEFAULT_SHADOW_ROUNDS,
    DEFAULT_STATE_PATH,
    IMPLEMENTER_IDENTITIES,
    MERGE_IDENTITY,
    PARTIAL_LABELS,
    MergeDecision,
    MergeGateway,
    MergePolicy,
    MergeService,
    MergeState,
    MergeStateStore,
    PullRequest,
    higher_risk,
    make_merge_policy,
    review_summary,
    risk_from_declaration,
    risk_from_labels,
)
from dev_org.core.node_lease import LeaseRefusedError, LeaseState, NodeLeaseService
from dev_org.core.node_status import NodeStatusService, NodeStatusView
from dev_org.core.nodes import NodeRegistry, NodeStatus, TaskRequirements, WorkerNode
from dev_org.core.parallel import ContractChange, ParallelAssignmentService, Workspace, WorkspaceConflictError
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
from dev_org.core.tmux_sessions import TmuxSessions
from dev_org.core.work_view import STALE_AFTER, WorkView
from dev_org.state.models import Reservation, Task

__all__ = [
    "CD_LINE",
    "DEFAULT_RISK_RULES",
    "DEFAULT_RULES_VERSION",
    "DEFAULT_SHADOW_ROUNDS",
    "DEFAULT_STATE_PATH",
    "FROM_OPERATOR",
    "IMPLEMENTER_IDENTITIES",
    "LEAD_KIND",
    "MANIFEST_VERSION",
    "MARKER",
    "MERGE_IDENTITY",
    "PARTIAL_LABELS",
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
    "AgentCard",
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
    "MergeAdapter",
    "MergeDecision",
    "MergeGateway",
    "MergePolicy",
    "MergeService",
    "MergeState",
    "MergeStateStore",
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
    "PullRequest",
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
    "higher_risk",
    "independent_review_required",
    "judge_in_temporary_home",
    "link_line",
    "make_merge_policy",
    "make_record",
    "needs_you_item",
    "open_dependencies",
    "qualified_record",
    "ready_reasons",
    "refused_record",
    "review_summary",
    "risk_from_declaration",
    "risk_from_labels",
    "risk_section",
    "say_for",
    "select",
    "switch_block",
    "temporary_home",
]
